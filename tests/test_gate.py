import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import torch

from approaches.subword_ctc import facade
from tests.test_direct_ctc import project_root


class Gate(unittest.TestCase):
    def test_dev_constraints(self):
        base = dict(empty_positive=3, fp=2, cer=.4, token_f1=.6)
        good = dict(base, empty_positive=2)
        self.assertEqual(facade.select_dev(base, {"gate": good}), "gate")
        for field, value in (("empty_positive", 3), ("fp", 3), ("cer", .401), ("token_f1", .599)):
            with self.subTest(field=field):
                self.assertEqual(facade.select_dev(base, {"gate": dict(good, **{field: value})}), "e11")

    def test_cuda_probe(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = subprocess.check_output([sys.executable, "-m", "approaches.subword_ctc",
                                              "--root", project_root(), "--state", tmp, "--gate", "--probe"])
            folder = Path(json.loads(output)["artifacts"])
            diagnostics = json.loads((folder / "training.json").read_text())
            self.assertTrue(any(r["layer"] == "context.2" and r["update_norm"] > 0 for r in diagnostics))
            self.assertFalse((folder / "decision.json").exists())
            checkpoint = folder / "head-0.pt"
            state = torch.load(checkpoint, weights_only=True)
            inputs = np.ones((32, state["width"]), dtype=np.float32)
            self.assertIsInstance(facade.predict(inputs, checkpoint=checkpoint), list)
            with self.assertRaisesRegex(ValueError, "five epochs"):
                facade.calibrate(project_root(), state=Path(tmp), training=folder.parent.name)
