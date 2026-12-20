import unittest

from approaches.direct_ctc.facade import dataset_v2, plan_epoch
from tests.test_direct_ctc import project_root


class Baseline(unittest.TestCase):
    def test_locked_split(self):
        root = project_root()
        validation = root / "runs/direct007/1418201713c244ae87f35e861259a100/results/validation.json"
        manifest = root / "runs/dataset_v2/combined.jsonl"
        with self.assertRaisesRegex(ValueError, "validation"):
            dataset_v2(root, manifest=manifest, validation=manifest)
        data = dataset_v2(root, manifest=manifest, validation=validation)
        self.assertEqual(len(data["validation"]), 64)
        positives = data["positive"]
        self.assertEqual(len({r["pcm_sha256"] for r in positives}), 3276)
        self.assertFalse(any(r["training_allowed"] for r in positives))
        self.assertEqual(sum(r["edge"] == "crossing" for r in positives), 151)
        seen = set()
        for epoch in range(5):
            plan = plan_epoch(data, seed=42, epoch=epoch, recipe="original")
            self.assertEqual(len(plan["rows"]), 6552)
            self.assertTrue(all(r["variant"] == "original" for r in plan["rows"]))
            seen.update(r["id"] for r in plan["rows"] if not r["words"])
        self.assertEqual(len(seen), 16380)

    def test_probe(self):
        import json
        import tempfile
        from pathlib import Path

        from approaches.direct_ctc.facade import train

        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            result = train(project_root(), state=state, config={"series": "probe"}, lr=0.001)
            folder = Path(result["checkpoint"]).parent
            self.assertTrue((folder / "head-0.pt").is_file())
            vocab = set(json.loads((folder / "vocabulary.json").read_text()))
            plan = json.loads((folder / "epoch-0.json").read_text())
            self.assertEqual(vocab, {w for r in plan["rows"] for w in r["words"]})
            beam = json.loads((folder / "beam-0.json").read_text())
            self.assertEqual(len(beam), 64)
            self.assertTrue(all(w in vocab for r in beam for w in r["prediction"]))
            self.assertTrue((state / "artifacts" / result["run_id"] / "artifacts" / "beam-0.json").is_file())
