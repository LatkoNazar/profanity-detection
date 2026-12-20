import hashlib
import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from approaches.direct_ctc.facade import calibration_dev


class DevCache(unittest.TestCase):
    def test_dev_manifest(self):
        root = Path(__file__).resolve().parents[1]
        if root.parent.name == ".worktrees":
            root = root.parent.parent
        with tempfile.TemporaryDirectory() as directory:
            rows = calibration_dev(root, state=Path(directory), manifest_only=True)
            self.assertEqual(Counter(r["quality"] for r in rows), dict(negative=10595, weak=21, agreed=5))
            self.assertEqual(len({r["id"] for r in rows}), 10621)
            self.assertEqual(len({r["group"] for r in rows if r["words"]}), 2)
            (Path(directory) / "cache.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "dev cache"):
                calibration_dev(root, state=Path(directory))

    def test_rejects_group_id_or_pcm_in_training_or_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            luna = root / "runs/luna02"
            (luna / "input").mkdir(parents=True)
            (luna / "missed").mkdir()
            (luna / "findings.jsonl").touch()
            (luna / "missed/results.jsonl").touch()
            row = dict(n=1, id="pcm", group="group", old="background", split="dev", ref="a", asr="a")
            (luna / "input/source.jsonl").write_text(json.dumps(row))
            baseline = root / "runs/direct015/9f46bd1bb1704b56838c1ffe01b198a5/results"
            baseline.mkdir(parents=True)
            for key, shared in (("group", "group"), ("id", "pcm"), ("pcm_sha256", "pcm")):
                overlap = [dict({"id": "other", "group": "different"}, **{key: shared})]
                for training in (True, False):
                    (baseline / "validation.json").write_text(json.dumps([] if training else overlap))
                    for epoch in range(5):
                        rows = overlap if training and epoch == 4 else []
                        sha = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
                        (baseline / f"epoch-{epoch}.json").write_text(json.dumps(dict(rows=rows, sha256=sha)))
                    with self.assertRaisesRegex(ValueError, "dev overlap"):
                        calibration_dev(root, state=root / "dev", manifest_only=True)
