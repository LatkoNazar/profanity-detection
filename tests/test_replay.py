import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from approaches.subword_ctc import facade
from tests.test_direct_ctc import project_root


class Replay(unittest.TestCase):
    def test_changed_control(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runs = root / "runs"
            (runs / "direct007").mkdir(parents=True)
            for name in ("direct008", "direct015"):
                (runs / name).symlink_to(project_root() / "runs" / name)
            data = json.loads((project_root() / "runs/direct007/validation.json").read_text())
            (runs / "direct007/validation.json").write_text(json.dumps(data[::-1]))
            with self.assertRaisesRegex(ValueError, "changed input"):
                facade.diagnose(root, state=root / "state", size=128)

    def test_cuda_cli(self):
        from mlflow import MlflowClient

        with tempfile.TemporaryDirectory() as state:
            output = subprocess.check_output([sys.executable, "-m", "approaches.subword_ctc",
                                              "--root", project_root(), "--state", state,
                                              "--size", "128", "--diagnose"])
            result = json.loads(output)
            folder = Path(result["artifacts"])
            data = json.loads((folder / "report.json").read_text())
            self.assertEqual(len(data["full"]["clips"]), 64)
            self.assertEqual(data["full"]["metrics"]["cer"], 130 / 235)
            self.assertEqual(len(data["mask_half"]["clips"]), 64)
            self.assertTrue(any(clip["frames"] % 2 for clip in data["full"]["clips"]))
            for full, deleted in zip(data["full"]["clips"], data["delete_half"]["clips"], strict=True):
                self.assertEqual(deleted["id"], full["id"])
                self.assertEqual(deleted["frames"], (full["frames"] + 1) // 2)
            self.assertEqual(data["full"]["metrics"]["token_matches"], 30)
            self.assertEqual(data["alpha_05"]["metrics"]["empty_positive"], 4)
            self.assertEqual(data["alpha_0"]["metrics"]["fp"], 24)
            self.assertEqual(data["no_past"]["metrics"]["fn"], 10)
            self.assertEqual(data["no_bias"]["metrics"]["fp"], 7)
            self.assertEqual(data["mask_half"]["metrics"]["fn"], 9)
            self.assertEqual(data["delete_half"]["metrics"]["fn"], 17)
            self.assertEqual(data["delete_half"]["metrics"]["character_errors"], 170)
            miss = next(row for row in data["full"]["clips"] if row["id"].startswith("fb9c4e13ed82"))
            self.assertAlmostEqual(miss["margin"], -.31584, places=4)
            self.assertLess(abs(miss["ig_delta"]), .001)
            self.assertTrue(any(r["update_ratio"] > 0 for r in data["training"]))
            self.assertTrue(list(folder.glob("fb9c4e13ed82*.png")))
            self.assertTrue(list((folder / "tensorboard").glob("events.*")))
            client = MlflowClient(tracking_uri=f"sqlite:///{state}/mlflow.db")
            run = client.get_run(result["run_id"])
            self.assertEqual(run.info.status, "FINISHED")
            self.assertEqual(run.data.metrics["full/token_f1"], data["full"]["metrics"]["token_f1"])
