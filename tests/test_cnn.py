import csv
import hashlib
import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

from approaches.cnn.facade import predict
from modules.training.facade import train
from shared.audio.facade import read_clip


class CnnTest(unittest.TestCase):
    def test_legacy_training_and_onnx_prediction(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            manifest = root / "manifest.csv"
            with manifest.open("w", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(["id", "path", "label", "group", "split"])
                for i in range(4):
                    path = root / f"{i}.wav"
                    pcm = np.full(10000, i * 4096, dtype="<i2")
                    sf.write(path, pcm, 16000)
                    writer.writerow([hashlib.sha256(pcm).hexdigest(), path.name, i % 2,
                                     str(i), "train" if i < 2 else "val"])
            report = train(manifest, root, epochs=1)
            clips = np.stack([read_clip(root / f"{i}.wav") for i in (2, 3)])
            predictions = predict(clips, state=root, cache=None)
            self.assertEqual(2, len(predictions))
            for item in predictions:
                self.assertEqual(report["run_id"], item["model_id"])
                self.assertTrue(0 <= item["score"] <= 1)
                self.assertEqual(int(item["score"] >= 0.5), item["label"])
            loss = -np.log([1 - predictions[0]["score"], predictions[1]["score"]]).mean()
            self.assertAlmostEqual(report["val_loss"], loss, places=5)
