import json
import tempfile
import unittest
from pathlib import Path

from approaches.direct_ctc.facade import dataset_v2, plan_epoch, train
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

    def test_e04_rejects_conflicting_rate_before_loading_weights(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaisesRegex(ValueError, "learning rate"):
                train(root, state=root / "state", config={"series": "e04"}, lr=0.003)

    def test_probe(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            result = train(project_root(), state=state, config={"series": "probe"})
            folder = Path(result["checkpoint"]).parent
            self.assertEqual(json.loads((folder / "config.json").read_text())["lr"], 0.001)
            self.assertTrue((folder / "head-0.pt").is_file())
            vocab = set(json.loads((folder / "vocabulary.json").read_text()))
            plan = json.loads((folder / "epoch-0.json").read_text())
            self.assertEqual(vocab, {w for r in plan["rows"] for w in r["words"]})
            beam = json.loads((folder / "beam-0.json").read_text())
            self.assertEqual(len(beam), 64)
            self.assertTrue(all(w in vocab for r in beam for w in r["prediction"]))
            self.assertTrue((state / "artifacts" / result["run_id"] / "artifacts" / "beam-0.json").is_file())
