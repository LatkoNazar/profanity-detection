import csv
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from modules.training.facade import train
import numpy as np
import soundfile as sf



class TrainingTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.state = root / "state"
        self.manifest = root / "manifest.csv"
        self.rows = []
        for i in range(6):
            path = root / f"{i}.wav"
            pcm = (10000 * np.sin(np.arange(16000) * (0.1 + i * 0.04))).astype("<i2")
            sf.write(path, pcm, 16000)
            self.rows.append([hashlib.sha256(pcm).hexdigest(), path.name, i % 2, str(i),
                              "train" if i < 4 else "val"])
        self.write_manifest()

    def write_manifest(self):
        with self.manifest.open("w", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["id", "path", "label", "group", "split"])
            writer.writerows(self.rows)

    def test_resume_from_best(self):
        first = train(self.manifest, self.state, limit=2, epochs=1)
        self.assertTrue(first["promoted"])
        best = json.loads((self.state / "best.json").read_text())
        self.assertEqual(first["run_id"], best["run_id"])
        self.assertEqual({0, 1}, {r[2] for r in self.rows if r[0] in first["new_ids"]})
        second = train(self.manifest, self.state, limit=0, epochs=1)
        self.assertEqual(first["run_id"], second["parent"])
        self.assertEqual({r[0] for r in self.rows[:4]} - set(first["new_ids"]),
                         set(second["new_ids"]))
        self.assertEqual(4, second["train_count"])

    def test_no_delta_and_fresh_tie(self):
        first = train(self.manifest, self.state, limit=0, epochs=1)
        pointer = self.state / "best.json"
        before = pointer.read_bytes()
        self.assertEqual("no-delta", train(self.manifest, self.state)["status"])
        repeat = train(self.manifest, self.state, limit=0, epochs=1, fresh=True)
        self.assertIsNone(repeat["parent"])
        self.assertFalse(repeat["promoted"])
        self.assertEqual(before, pointer.read_bytes())
        from mlflow import MlflowClient
        client = MlflowClient(tracking_uri=f"sqlite:///{self.state}/mlflow.db")
        champion = client.get_run(first["run_id"])
        self.assertEqual(first["manifest_hash"], champion.data.tags["manifest_hash"])
        self.assertTrue(champion.data.tags["mlflow_version"])
        self.assertTrue(champion.data.tags["mlflow.source.git.commit"])
        snapshot = json.loads((self.state / "runs" / first["run_id"] / "snapshot.json").read_text())
        self.assertEqual(first["new_ids"], snapshot["new_ids"])
        self.assertEqual("0.wav", Path(snapshot["paths"][self.rows[0][0]]).name)
        self.assertEqual(2, first["onnx_checked"])
        self.assertEqual("true", champion.data.tags["champion"])
        self.assertEqual(first["val_f1"], champion.data.metrics["val_f1"])
        self.assertEqual("false", client.get_run(repeat["run_id"]).data.tags["champion"])
        self.assertIn("model.pt", [f.path for f in client.list_artifacts(repeat["run_id"])])
        self.rows[0][2] = 1
        self.write_manifest()
        with self.assertRaisesRegex(ValueError, "changed training"):
            train(self.manifest, self.state)
        self.rows[0][2] = 0
        self.rows[-1][3] = "other"
        self.write_manifest()
        with self.assertRaisesRegex(ValueError, "validation drift"):
            train(self.manifest, self.state, fresh=True)

    def test_validation_checks(self):
        first = train(self.manifest, self.state, limit=3, dry_run=True)
        self.rows.reverse()
        self.write_manifest()
        self.assertEqual(first, train(self.manifest, self.state, limit=3, dry_run=True))
        self.assertFalse((self.state / "mlflow.db").exists())
        self.rows.append(self.rows[0])
        self.write_manifest()
        with self.assertRaisesRegex(ValueError, "duplicate ID"):
            train(self.manifest, self.state, dry_run=True)
        self.rows.pop()
        self.rows[-1][3] = self.rows[0][3]
        self.write_manifest()
        with self.assertRaisesRegex(ValueError, "group leakage"):
            train(self.manifest, self.state, dry_run=True)
        self.rows[-1][3] = "0"
        self.rows[-1][1] = self.rows[0][1]
        self.write_manifest()
        with self.assertRaisesRegex(ValueError, "PCM hash mismatch"):
            train(self.manifest, self.state, dry_run=True)
