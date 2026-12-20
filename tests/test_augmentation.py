import unittest
from collections import Counter

import numpy as np

from approaches.direct_ctc.facade import plan_epoch
from shared.audio.facade import augment


class Augmentation(unittest.TestCase):
    def test_paired_waveforms(self):
        data = dict(version="v2", positive=[dict(id=str(i)) for i in range(11)],
                    negative=[dict(id=str(i)) for i in range(11, 66)])
        variants = {"original", "gain", "noise", "bass", "speed"}
        seen = set()
        for epoch in range(5):
            rows = plan_epoch(data, seed=42, epoch=epoch, recipe="e05")["rows"]
            baseline = plan_epoch(data, seed=42, epoch=epoch)["rows"]
            self.assertEqual([r["id"] for r in rows], [r["id"] for r in baseline])
            counts = [Counter(r["variant"] for r in rows if (int(r["id"]) < 11) == positive)
                      for positive in (True, False)]
            self.assertEqual(*counts)
            seen.update(r["variant"] for r in rows if r["id"] == "0")
        self.assertEqual(seen, variants)
        signal = np.sin(np.arange(21000) * 0.02).astype("float32")
        for recipe in variants:
            out = augment(signal, recipe=recipe, seed=42)
            self.assertEqual(out.shape, (20000 if recipe == "speed" else 21000,))
            self.assertLessEqual(np.max(np.abs(out)), 1)
            np.testing.assert_array_equal(out, augment(signal, recipe=recipe, seed=42))
            self.assertFalse(augment(signal * 0, recipe=recipe, seed=1).any())

    def test_levels_and_invalid_samples(self):
        signal = (0.1 * np.sin(np.arange(16000) * np.pi / 200)).astype("float32")
        noise = augment(signal, recipe="noise", seed=42)
        self.assertFalse(np.array_equal(noise, augment(signal, recipe="noise", seed=43)))
        snr = 10 * np.log10(np.mean(signal**2) / np.mean((noise - signal)**2))
        self.assertAlmostEqual(float(snr), 20, places=4)
        for recipe, db in (("gain", -4), ("bass", 4)):
            output = augment(signal, recipe=recipe, seed=42)
            self.assertAlmostEqual(float(20 * np.log10(np.std(output) / np.std(signal))), db, places=1)
        for invalid in (signal[:, None], signal[:0], signal * 20, signal * np.nan):
            with self.assertRaises(ValueError):
                augment(invalid, recipe="speed", seed=42)

    def test_probe_and_cache_integrity(self):
        import json
        import tempfile
        from pathlib import Path

        from approaches.direct_ctc.facade import train
        from tests.test_direct_ctc import project_root

        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            config = {"series": "probe-e05"}
            train(project_root(), state=state, config={"series": "probe"})
            result = train(project_root(), state=state, config=config)
            folder = Path(result["checkpoint"]).parent
            rows = json.loads((folder / "epoch-0.json").read_text())["rows"]
            self.assertEqual(len({r["feature_key"] for r in rows}), 10)
            self.assertEqual(len(json.loads(Path(result["predictions"]).read_text())), 64)
            speed = next(r for r in rows if r["variant"] == "speed")
            path = next(state.glob(f"fbank-*/{speed['feature_key']}.npy"))
            expected = path.read_bytes()
            path.with_suffix(".sha256").unlink()
            path.write_bytes(b"incomplete")
            train(project_root(), state=state, config=config)
            self.assertEqual(path.read_bytes(), expected)
            self.assertTrue(path.with_suffix(".sha256").is_file())
            path.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "cache"):
                train(project_root(), state=state, config=config)
