import json
import subprocess
import sys
import tempfile
import unittest
from importlib import import_module
from pathlib import Path

import numpy as np
import torch

from approaches.direct_ctc.facade import evaluate, predict_cached, train
from tests.test_direct_ctc import project_root


class Heads(unittest.TestCase):
    def test_fixed_protocol(self):
        for override in (dict(seed=0), dict(lr=.1), dict(config=dict(series="e08", device="cpu"))):
            options = dict(config=dict(series="e08"), state=None, data=None)
            with self.assertRaises(ValueError):
                train(project_root(), **(options | override))

    def test_repeated_words(self):
        words = ["а", "а", "б"]
        row = dict(words=words, prediction=words, quality="agreed")
        self.assertEqual(evaluate([row])["hits"], 3)
        self.assertEqual(evaluate([dict(row, prediction=["б", "а", "а"])])["hits"], 2)

    def test_decoding_excludes_padding(self):
        head = torch.nn.Linear(1, 4)
        with torch.no_grad():
            head.weight.copy_(torch.tensor([[0.], [20.], [0.], [0.]]))
            head.bias.copy_(torch.tensor([0., 0., 10., 0.]))
        rows = [dict(id="short", words=["а"]), dict(id="long", words=["аб"])]
        with tempfile.TemporaryDirectory() as cache:
            np.save(Path(cache) / "short.npy", np.array([[1.]], dtype=np.float32))
            np.save(Path(cache) / "long.npy", np.array([[1.], [0.]], dtype=np.float32))
            predictions = predict_cached(head, Path(cache), rows, batch_size=2,
                                         alphabet="_аб ", vocabulary={"а", "аб"})
        for decoder in ("prediction", "beam"):
            self.assertEqual([row[decoder] for row in predictions], [["а"], ["аб"]])

    def test_probe(self):
        self.check_probe("direct_ctc", ["--e08"])

    def test_cnn_probe(self):
        self.check_probe("temporal_ctc", [], history=4)

    def test_transformer_probe(self):
        self.check_probe("transformer_ctc", [], history=4)

    def check_probe(self, approach, flags, history=None):
        facade = import_module(f"approaches.{approach}.facade")
        root = project_root()
        with tempfile.TemporaryDirectory() as state:
            subprocess.run([sys.executable, "-m", f"approaches.{approach}", "--root", root,
                            *flags, "--probe", "--state", state], check=True,
                           stdout=subprocess.DEVNULL)
            folder, = Path(state).glob("*/results")
            checkpoint = folder / "head-0.pt"
            config = json.loads((folder / "config.json").read_text())
            cache = root / "runs/direct008/e04" / config["cache"]
            rows = json.loads((folder / "validation-0.json").read_text())
            self.assertEqual(len(rows), 64)
            chunk = np.load(cache / (rows[0]["id"] + ".npy"))
            stats = facade.benchmark(chunk, checkpoint=checkpoint)
            self.assertEqual(stats["frames"], 64)
            logged = json.loads((folder / "benchmark.json").read_text())
            self.assertEqual(stats["parameters"], logged["parameters"])
            self.assertGreater(logged["p95_ms"], 0)
            control = json.loads((root / "runs/direct007/validation.json").read_text())
            self.assertEqual([r["words"] for r in rows], [r["words"] for r in control])
            for row in rows[:4]:
                features = np.load(cache / (row["id"] + ".npy"))
                scores = facade.frame_scores(features, checkpoint=checkpoint)
                if history is not None:
                    clipped = facade.frame_scores(features[1:], checkpoint=checkpoint)
                    np.testing.assert_allclose(scores[history+1:], clipped[history:], atol=1e-5, rtol=1e-5)
                    self.assertFalse(np.allclose(scores[history], clipped[history-1]))
                for tail in (np.zeros_like(features[:17]), np.ones_like(features[:13])):
                    extended = facade.frame_scores(np.concatenate((features, tail)), checkpoint=checkpoint)
                    np.testing.assert_allclose(scores, extended[:len(features)], atol=1e-5, rtol=1e-5)
                ids = torch.as_tensor(scores).argmax(-1).unique_consecutive().tolist()
                words = "".join(config["alphabet"][i] for i in ids if i).split()
                self.assertEqual(words, row["prediction"])
