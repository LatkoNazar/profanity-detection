import csv
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from shared.dataset.facade import build
from tests.test_dataset_v3 import prepare
from tests.test_v3_background import add_background


class RepairTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        config = prepare(self.root)
        add_background(self.root)
        self.source = build(config)
        self.reviews = self.root / "reviews"
        self.reviews.mkdir()
        self.config = replace(config, reviews=self.reviews)
        row = json.loads(self.source.manifests["positives"].read_text())
        self.review = dict(id=row["id"], old=["хуй", "знает"], words=["хуй"], reason="core",
                           uncertain=False, note="phrase", reviewer="agent")
        self.write(self.review)

    def write(self, *rows):
        (self.reviews / "01.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))

    def test_preserves_strict_and_pairs_once(self):
        report = build(self.config)
        positive, background = map(json.loads, report.manifests["train"].read_text().splitlines())
        self.assertEqual(positive["words"], ["хуй"])
        self.assertEqual(positive["review"], self.review)
        self.assertFalse(positive["training_allowed"])
        self.assertEqual(positive["id"], background["paired_with"])
        self.assertEqual(background["words"], [])
        self.assertEqual(report.manifests["strict"].read_bytes(), self.source.manifests["positives"].read_bytes())
        second = self.root / "second"
        subprocess.run([sys.executable, "-m", "shared.dataset", "--root", str(self.root),
                        "--reviews", str(self.reviews), "--output", str(second)], check=True, capture_output=True)
        for path in report.output.iterdir():
            self.assertEqual(path.read_bytes(), (second / path.name).read_bytes())

    def test_incomplete_or_invalid_decisions_stop_publication(self):
        for rows in [[], [self.review, self.review], [self.review, dict(self.review, id="extra")],
                     [dict(self.review, old=["stale"])], [dict(self.review, reason="bogus")],
                     [dict(self.review, words=["хуй знает"])], [dict(self.review, words=[])],
                     [dict(self.review, words=None)], [dict(self.review, reason="keep")], [dict(self.review, note="", reason="exclude", words=[])]]:
            with self.subTest(rows=rows):
                self.write(*rows)
                with self.assertRaises(ValueError):
                    build(self.config)
                self.assertFalse((self.root / "runs/dataset_v3_1").exists())

    def test_preserves_order_repeats_and_disagreement(self):
        words = ["ёб", "блядь", "нахуй", "нахуй"]
        self.write(dict(self.review, words=words, reason="repeat", note="Два повтори."))
        report = build(self.config)
        row = json.loads(report.manifests["positives"].read_text())
        self.assertEqual(row["words"], words)
        self.assertTrue(row["uncertain"])
        self.assertTrue(row["selected"])
        self.assertEqual(row["stock"]["transcript"], "Ну, ХУЙ знает.")

    def test_excluded_clip_is_never_background(self):
        self.write(dict(self.review, reason="exclude", words=[], note="Пошкоджено."))
        report = build(self.config)
        self.assertEqual(report.counts["train"], 0)
        self.assertEqual(json.loads(report.manifests["excluded"].read_text())["id"], self.review["id"])

    def test_changed_control_blocks_publication(self):
        (self.root / "runs/direct007/validation.json").write_text("[]")
        with self.assertRaisesRegex(ValueError, "changed input"):
            build(self.config)

    def test_held_group_and_audio_collisions_block_publication(self):
        path = self.source.manifests["controls"]
        summary = self.source.output / "summary.json"
        info = json.loads(summary.read_text())
        control, dev = map(json.loads, path.read_text().splitlines())
        for row in (dict(control, id=self.review["id"]), dict(control, group="train")):
            path.write_text(json.dumps(row) + "\n" + json.dumps(dev) + "\n")
            info["manifest_sha256"][path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
            summary.write_text(json.dumps(info))
            with self.assertRaisesRegex(ValueError, "collision"):
                build(self.config)

    def test_disputed_v3_phrase_and_fused_word_rejoin_train(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = prepare(root)
            add_background(root)
            combined = root / "runs/dataset_v2/combined.jsonl"
            stock = root / "runs/label_audit_019/stock.jsonl"
            phrases = root / "runs/label_audit_018/phrases.csv"
            old = "ёб твою мать блядькажи нахуй нахуй".split()
            matches = ["ёб твою мать", "блядькажи", "нахуй", "нахуй"]
            source = json.loads(combined.read_text())
            source["original"].update(ref=" ".join(old), words=old, matches=dict(ref=matches, asr=[]))
            source["profanity"]["words"] = old
            combined.write_text(json.dumps(source))
            replay = json.loads(stock.read_text())
            replay.update(words=old, transcript="Блядь кажи, нахуй.")
            replay["runtime"]["input_sha256"] = hashlib.sha256(combined.read_bytes()).hexdigest()
            stock.write_text(json.dumps(replay))

            with phrases.open("w") as stream:
                writer = csv.writer(stream)
                writer.writerow(["split", "id", "source_n", "source", "expression", "words_json",
                                 "matches_json", "source_text"])
                writer.writerow(["train", source["id"], 1, "ref", matches[0], json.dumps(old),
                                 json.dumps(matches), source["original"]["ref"]])
            original = build(config)
            self.assertEqual(original.counts["train"], 0)
            words = ["ёб", "блядь", "нахуй", "нахуй"]
            self.write(dict(self.review, old=old, words=words, reason="split", note="Відділено кажи."))
            report = build(replace(config, reviews=self.reviews))
            row, negative = map(json.loads, report.manifests["train"].read_text().splitlines())
            self.assertEqual(row["words"], words)
            self.assertFalse(row["v3_selected"])
            self.assertTrue(row["uncertain"])
            self.assertEqual(negative["paired_with"], row["id"])
