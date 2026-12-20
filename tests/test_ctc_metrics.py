import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from approaches.direct_ctc.facade import evaluate


def row(words, prediction, quality="agreed"):
    return dict(words=words, prediction=prediction, quality=quality)


class CharacterMetrics(unittest.TestCase):
    def test_background_and_empty_denominators(self):
        empty = evaluate([row([], [])])
        for key in ("cer", "cer_no_spaces", "character_f1", "partial_f1", "presence_f1"):
            self.assertIsNone(empty[key])
        self.assertEqual(empty["f1"], 0)
        self.assertEqual(empty["tn"], 1)
        background = evaluate([row([], ["аб", "в"])])
        self.assertIsNone(background["cer"])
        self.assertEqual(background["edits"], 4)
        self.assertEqual(background["edits_no_spaces"], 3)
        self.assertEqual(background["reference_chars"], 0)
        self.assertEqual(background["presence_f1"], 0)

    def test_clip_boundaries_and_quality(self):
        scores = evaluate([row(["і"], ["и"]), row(["а"], [], "weak"), row([], ["ааб"], "background")])
        self.assertEqual(scores["cer"], 2.5)
        self.assertEqual(scores["character_f1"], 0)
        self.assertEqual(scores["partial_f1"], 0)
        self.assertEqual(scores["presence_f1"], .5)
        self.assertEqual(scores["agreed_tp"], 1)
        self.assertEqual(scores["weak_fn"], 1)
        self.assertEqual(scores["fp"], 1)

    def test_space_and_ordered_weighted_matching(self):
        scores = evaluate([row(["аб", "в"], ["абв"])])
        self.assertEqual(scores["cer"], .25)
        self.assertEqual(scores["cer_no_spaces"], 0)
        self.assertAlmostEqual(scores["partial_f1"], 4/9)
        self.assertEqual(scores["character_f1"], 6/7)
        repeat = evaluate([row(["аб", "ав", "ав"], ["ав"])])
        self.assertEqual(repeat["partial_f1"], .5)
        swapped = evaluate([row(["а", "б"], ["б", "а"])])
        self.assertEqual(swapped["partial_f1"], .5)
        self.assertEqual(swapped["f1"], .5)


class HistoricalClient(unittest.TestCase):
    def test_comparison_requires_matching_control_and_scores(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            control = root / "runs/direct007"
            control.mkdir(parents=True)
            labels = [dict(row(["а"], []), id=str(i), source="test") for i in range(64)]
            for label in labels:
                del label["prediction"]
            (control / "validation.json").write_text(json.dumps(labels))
            rows = [dict(label, prediction=["а"], beam=[], frames=3) for label in labels]
            history = [dict(epoch=i, f1=1, agreed_f1=1, weak_f1=0,
                            beam_f1=0, beam_agreed_f1=0, beam_weak_f1=0) for i in range(5)]
            for series in ["e04", "e05"]:
                folder = root / series
                folder.mkdir()
                (folder / "history.json").write_text(json.dumps(history))
                for i in range(5):
                    (folder / f"validation-{i}.json").write_text(json.dumps(rows))
            command = [sys.executable, "-m", "approaches.direct_ctc", "--root", tmp,
                       "--e06", root / "e04", root / "e05"]
            result = subprocess.run(command, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(Path(json.loads(result.stdout)["report"]).read_text())
            self.assertEqual(len(report), 20)
            self.assertEqual(report[-1]["metrics"]["cer"], 1)
            for bad in [rows[::-1], rows[:-1], *[
                [dict(rows[0], **change), *rows[1:]]
                for change in [dict(id="x"), dict(source="x"), dict(words=[]), dict(beam=["а"])]
            ]]:
                (folder / "validation-4.json").write_text(json.dumps(bad))
                failed = subprocess.run(command, text=True, capture_output=True)
                self.assertNotEqual(failed.returncode, 0)
                self.assertIn("mismatch", failed.stderr)
