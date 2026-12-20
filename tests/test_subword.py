import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

from approaches.subword_ctc import facade
from tests.test_direct_ctc import project_root


E09 = "facb2a386e3b4d2ba8bc7886fbd4d2f5"


class Subwords(unittest.TestCase):
    def test_targets(self):
        plan = project_root() / "runs/direct013" / E09 / "results/epoch-0.json"
        rows = json.loads(plan.read_text())["rows"]
        codec = facade.tokenizer(rows + rows, size=128)
        self.assertEqual(codec.lines, 3276)
        self.assertEqual(codec.encode([]), [])
        with self.assertRaises(ValueError):
            codec.encode(["λ"])
        words = ["ґ", "ґ", "э"]
        ids = codec.encode(["Ґ", "", "ґ", "Э"])
        self.assertEqual(codec.decode([x for i in ids for x in (i, i, 0)]), words)
        self.assertEqual(codec.encode(["нахуй", "нахуй"]), [8, 8])
        self.assertEqual(codec.decode([8, 8, 0, 8]), ["нахуй", "нахуй"])
        self.assertTrue(all(codec.encode([w]) for w in ("fuck", "fucking", "мазафака", "фурійоби")))
        repeated = codec.encode(["ґ"])
        self.assertEqual(codec.decode(repeated + [0, repeated[-1]]), ["ґґ"])

    def test_cli_reload(self):
        root = project_root()
        with tempfile.TemporaryDirectory() as state:
            command = [sys.executable, "-m", "approaches.subword_ctc", "--root", root]
            subprocess.run([*command, "--size", "128", "--probe", "--state", state], check=True)
            folder, = Path(state).glob("*/results")
            config = json.loads((folder / "config.json").read_text())
            self.assertEqual(config["corpus_lines"], 3276)
            self.assertEqual(config["tokenizer_sha256"],
                             "6f18d79ae44002424bf4941eeb6d93134e580a12e95192937c3923f43a568f64")
            rows = json.loads((folder / "predictions.json").read_text())
            self.assertEqual(len(rows), 64)
            checkpoint = folder / "head-0.pt"
            cache = root / "runs/direct008/e04" / config["cache"]
            path = cache / (rows[0]["id"] + ".npy")
            output = subprocess.check_output([*command, "--checkpoint", checkpoint, "--features", path])
            self.assertEqual(json.loads(output), rows[0]["prediction"])
            (folder / "tokenizer.model").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "tokenizer"):
                facade.predict(np.load(path), checkpoint=checkpoint)

    def test_changed_e09_stops_probe(self):
        for name, reason in (("validation-4", "control"), ("predictions", "control"),
                             ("config", "mismatch"), ("epoch-1", "plan")):
            with self.subTest(name=name):
                self.reject_changed_input(name + ".json", reason)

    def reject_changed_input(self, filename, reason):
        source = project_root()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            baseline = root / "runs/direct013" / E09 / "results"
            baseline.mkdir(parents=True)
            for name in ("direct007", "direct008"):
                (root / "runs" / name).symlink_to(source / "runs" / name)
            original = source / baseline.relative_to(root)
            for path in original.glob("*.json"):
                if path.name != filename:
                    (baseline / path.name).symlink_to(path)
            data = json.loads((original / filename).read_text())
            if filename == "config.json":
                data["seed"] = 43
            elif filename == "epoch-1.json":
                data["rows"].reverse()
            elif filename == "predictions.json":
                data[0]["words"] = ["зміна"]
            else:
                data.reverse()
            (baseline / filename).write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, f"E09 {reason}"):
                facade.train(root, state=root / "runs/direct015", size=128, probe=True)

    def test_constrained_repeated_words(self):
        import torch
        from approaches.direct_ctc.facade import predict_cached

        plan = project_root() / "runs/direct013" / E09 / "results/epoch-0.json"
        codec = facade.tokenizer(json.loads(plan.read_text())["rows"], size=128)
        words = ["нахуй", "нахуй", "бля"]
        path = [8, 8, 0, 8, 0, *codec.encode(["бля"])]
        logits = np.eye(128, dtype=np.float32)[path] * 30
        with tempfile.TemporaryDirectory() as cache:
            np.save(Path(cache) / "test.npy", logits)
            head = torch.nn.Linear(128, 128, bias=False)
            torch.nn.init.eye_(head.weight)
            row, = predict_cached(head, Path(cache), [dict(id="test", words=words)],
                                  batch_size=1, alphabet=codec, vocabulary=set(words))
            self.assertEqual(row["prediction"], words)
            self.assertEqual(row["beam"], words)
