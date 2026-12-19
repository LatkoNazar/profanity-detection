import unittest

from approaches.direct_ctc.facade import dataset, plan_epoch
from tests.test_direct_ctc import project_root


class Balanced(unittest.TestCase):
    def test_real_plans(self):
        data = dataset(project_root())
        self.assertEqual(len(data["positive"]), 746)
        self.assertEqual(len(data["negative"]), 129018)
        self.assertEqual(sum(r["quality"] == "agreed" for r in data["positive"]), 150)
        labels = {r["n"]: r for r in data["positive"]}
        self.assertEqual(labels[18438]["words"], ["fuck"])
        self.assertEqual(labels[18438]["source"], "ref")
        self.assertEqual(labels[6268]["omitted"], ["нахуй"])
        self.assertEqual(labels[6268]["words"], ["блядь"])
        self.assertEqual(labels[17740]["words"], ["блядь", "пиздец"] * 2)
        self.assertEqual(labels[62548]["words"], ["ебался", "въебался"])
        held = data["validation"]
        self.assertEqual(len(held), 64)
        self.assertEqual(len({r["group"] for r in held}), 11)
        for key in ("id", "group"):
            self.assertTrue({r[key] for r in held}.isdisjoint(
                r[key] for r in data["positive"] + data["negative"]))
        seen = set()
        for epoch in range(3):
            plan = plan_epoch(data, seed=42, epoch=epoch)
            self.assertEqual(plan, plan_epoch(data, seed=42, epoch=epoch))
            rows = plan["rows"]
            self.assertEqual(len(rows), 1492)
            self.assertEqual({r["id"] for r in rows if r["words"]},
                             {r["id"] for r in data["positive"]})
            seen.update(r["id"] for r in rows if not r["words"])
        self.assertEqual(len(seen), 2238)
        self.assertNotEqual(plan["sha256"], plan_epoch(data, seed=17, epoch=2)["sha256"])

    def test_wrap_and_short_pool(self):
        positives = [dict(id=i, words=["x"]) for i in range(3)]
        negatives = [dict(id=i, words=[]) for i in range(3, 8)]
        data = dict(positive=positives, negative=negatives)
        epochs = []
        for epoch in range(5):
            rows = plan_epoch(data, seed=7, epoch=epoch)["rows"]
            ids = {r["id"] for r in rows if not r["words"]}
            self.assertEqual(len(ids), 3)
            epochs.append(ids)
        self.assertEqual(len(epochs[0] | epochs[1]), 5)
        self.assertEqual(len(epochs[3] | epochs[4]), 5)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            plan_epoch(dict(data, negative=negatives + negatives), seed=7, epoch=0)
        with self.assertRaisesRegex(ValueError, "negatives"):
            plan_epoch(dict(data, negative=negatives[:2]), seed=7, epoch=0)

    def test_ordered_scores(self):
        from approaches.direct_ctc.facade import evaluate

        metrics = evaluate([
            dict(quality="agreed", words=["хуй", "хуй", "бля"], prediction=["бля", "хуй"]),
            dict(quality="weak", words=["нахуй"], prediction=["нахуй"]),
            dict(quality="negative", words=[], prediction=["бля"]),
            dict(quality="negative", words=[], prediction=[]),
        ])
        self.assertEqual(metrics["agreed_recall"], 1/3)
        self.assertEqual(metrics["weak_f1"], 1)
        self.assertEqual(metrics["precision"], .5)
        self.assertEqual(metrics["exact_rate"], .5)
        self.assertEqual(metrics["false_positive_rate"], .5)

    def test_balanced_training(self):
        import json
        import tempfile
        from pathlib import Path
        from approaches.direct_ctc.facade import train

        root = project_root()
        data = dataset(root)
        tiny = dict(data, positive=data["positive"][:2], negative=data["negative"][:6],
                    validation=data["validation"][::16])
        with tempfile.TemporaryDirectory() as folder:
            result = train(root, state=Path(folder), config=dict(epochs=3), data=tiny)
            path = Path(result["checkpoint"])
            self.assertTrue(path.is_file())
            self.assertEqual(result["clips"], 4)
            self.assertEqual(len(list(path.parent.glob("epoch-*.json"))), 3)
            self.assertTrue((Path(folder) / "artifacts" / result["run_id"] / "artifacts" / "head.pt").is_file())
            predictions = json.loads((path.parent / "predictions.json").read_text())
            self.assertEqual([r["id"] for r in predictions], [r["id"] for r in tiny["validation"]])
