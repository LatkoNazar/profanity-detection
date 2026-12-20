import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

from approaches.direct_ctc import facade


class DataAudit(unittest.TestCase):
    def test_repetitions_overlap_and_exact_duration_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            results = root / "e04/run/results"
            pcm = root / "runs/direct008/pcm"
            cache = root / "e04/features"
            data = root / "runs/dataset_v2"
            for folder in (pcm, results, cache, data):
                folder.mkdir(parents=True)
            (results / "config.json").write_text('{"cache":"features","epochs":1}')
            (results / "vocabulary.json").write_text('["твою"]')

            def row(key, samples, frames, words):
                values = np.ones(samples, dtype="<i2")
                sha = hashlib.sha256(values).hexdigest()
                np.save(pcm / sha, values.astype("float32") / 32768)
                np.save(cache / sha, np.zeros((frames, 4)))
                return dict(id=key, group="g", words=words, pcm_sha256=sha,
                            quality="weak", origin="v2", edge="crossing")

            a = row("a", 128000, 198, ["твою", "мать"])
            b = row("b", 127999, 198, [])
            c = row("c", 128001, 199, [])
            plan = results / "epoch-0.json"
            plan.write_text(json.dumps(dict(rows=[a, b, c, a])))
            validation = results / "validation.json"
            validation.write_text(json.dumps([dict(a, id="alias")]))
            manifest = data / "combined.jsonl"
            manifest.write_text(json.dumps(dict(a, audio={"pcm_sha256": a["pcm_sha256"]},
                                                profanity={"words": a["words"]})))
            (data / "windows.jsonl").write_text(json.dumps(dict(
                id="d", group="g", audio=dict(start_frame=0, end_frame=128000, rate=16000),
                profanity=dict(tier="no_evidence", words=[]), audio_checked=False)))
            before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
            report = facade.audit(root, plans=[plan], validation=validation, manifest=manifest)
            self.assertEqual(report["overlap_groups"], ["g"])
            self.assertEqual(report["duplicate_pcm"], {a["pcm_sha256"]: ["a", "alias"]})
            train = report["train"]
            self.assertEqual(train["repetitions"], {"a": 2})
            self.assertEqual(train["mismatch"], ["b"])
            self.assertEqual(train["rules"]["pcm"], {"positive": 1, "background": 0})
            self.assertEqual(train["oov"], {"a": ["мать"]})
            self.assertEqual(train["ordinary"]["a"], ["твою", "мать"])
            self.assertEqual(train["boundary"], ["a"])
            self.assertEqual(report["background"]["g"]["128000"]["candidate"], ["d"])
            self.assertEqual(report["background"]["g"]["128000"]["verified"], [])
            output = subprocess.check_output([sys.executable, "-m", "approaches.direct_ctc",
                                              "--root", root, "--e07", results])
            summary = json.loads(output)
            self.assertEqual(json.loads(Path(summary["report"]).read_text()), report)
            self.assertEqual(before, {p: p.read_bytes() for p in before})
