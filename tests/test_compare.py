import csv
import hashlib
import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

from approaches.compare import compare


def sign(clips, *, state, cache):
    return [{"label": int(x[0] > 0), "model_id": "sign-v1"} for x in clips]


def silence(clips, *, state, cache):
    return [{"label": 0, "model_id": "silent"} for _ in clips]


class ComparisonTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.state = self.root / "state"
        self.manifest = self.root / "manifest.csv"
        with self.manifest.open("w", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["id", "path", "label", "group", "split"])
            for i in range(6):
                pcm = np.full(16000, (-1 if i % 2 == 0 else 1) * (100 + i), dtype="<i2")
                path = self.root / f"{i}.wav"
                sf.write(path, pcm, 16000)
                writer.writerow([hashlib.sha256(pcm).hexdigest(), path.name, i % 2, i,
                                 "train" if i < 2 else "val"])

    def test_shared_validation(self):
        from mlflow import MlflowClient

        report = compare({"sign": sign, "silence": silence}, self.manifest,
                         state=self.state, cache=self.root, limit=2)
        client = MlflowClient(tracking_uri=f"sqlite:///{self.state}/mlflow.db")
        run = client.get_run(report["run_id"])
        self.assertEqual("FINISHED", run.info.status)
        self.assertEqual(1, run.data.metrics["sign.f1"])
        self.assertEqual(1, run.data.metrics["silence.fn"])
        self.assertEqual(0, run.data.metrics["silence.precision"])
        self.assertEqual(4, report["val_count"])
        self.assertNotEqual(report["validation_hash"], report["subset_hash"])
        with open(client.download_artifacts(run.info.run_id, "predictions.csv")) as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(["sign-v1"] * 2 + ["silent"] * 2, [row["model_id"] for row in rows])
        self.assertEqual([row["id"] for row in rows[:2]], [row["id"] for row in rows[2:]])
        self.assertFalse((self.state / "best.json").exists())

    def test_reproducible_full_set_and_drift(self):
        options = dict(state=self.state, cache=self.root)
        report = compare({"sign": sign}, self.manifest, **options)
        self.assertEqual(report["validation_hash"], report["subset_hash"])
        self.assertEqual(4, report["evaluated_count"])
        self.assertEqual(2, report["metrics"]["sign"]["tp"])
        pointer = self.state / "best.json"
        pointer.write_text('{"validation_hash":"different"}')
        with self.assertRaisesRegex(ValueError, "validation drift"):
            compare({"sign": sign}, self.manifest, **options)
        self.assertEqual('{"validation_hash":"different"}', pointer.read_text())

    def test_fails_incomplete_run(self):
        from mlflow import MlflowClient

        def missing(clips, *, state, cache):
            return []

        with self.assertRaisesRegex(ValueError, "prediction count"):
            compare({"missing": missing}, self.manifest, state=self.state, cache=self.root)
        client = MlflowClient(tracking_uri=f"sqlite:///{self.state}/mlflow.db")
        experiment = client.get_experiment_by_name("speech-comparison")
        run, = client.search_runs([experiment.experiment_id])
        self.assertEqual("FAILED", run.info.status)

    def test_frozen_manifest_required_even_without_champion(self):
        import json
        from approaches.tinyasr_finetuned.facade import predict

        folder = self.root / "finetuned"
        folder.mkdir()
        frozen = hashlib.sha256(self.manifest.read_bytes()).hexdigest()
        metadata = dict(manifest_sha256=frozen, sha256="f" * 64, checkpoint_sha256="c" * 64,
                        run_id="test", end_step=1001)
        (folder / "export.json").write_text(json.dumps(metadata))
        (folder / ("f" * 64 + ".tzf.gz")).touch()
        self.manifest.write_bytes(self.manifest.read_bytes().replace(b"\r\n", b"\n"))
        with self.assertRaisesRegex(ValueError, "manifest drift"):
            compare({"tinyasr_finetuned": predict}, self.manifest, state=self.state, cache=self.root)
        self.assertFalse(self.state.exists())
