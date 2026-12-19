import json
import os
import tempfile
import unittest
from pathlib import Path

from approaches.direct_ctc.facade import prepare


class DirectCTC(unittest.TestCase):
    @unittest.skipUnless(os.getenv("DIRECT_ROOT"), "requires local speech corpus")
    def test_fixed_real_clips(self):
        root = Path(os.environ["DIRECT_ROOT"])
        rows = prepare(root, root / "runs/direct006/test")
        self.assertEqual(len({row["id"] for row in rows}), 32)
        self.assertEqual(sum(bool(row["words"]) for row in rows), 16)
        self.assertTrue(any(len(set(r["words"])) < len(r["words"]) for r in rows))
        self.assertTrue(all(not row["audio_checked"] for row in rows))
        self.assertEqual(rows[0]["words"], ["спиздили", "спиздили"])
        self.assertEqual(rows[0]["samples"], 48960)
        self.assertEqual(rows[15]["words"], ["съёбывать", "нахуй", "бля", "съёбываю"])

    @unittest.skipUnless(os.getenv("DIRECT_ROOT"), "requires pretrained TinyASR")
    def test_reload(self):
        from approaches.direct_ctc.facade import train

        root = Path(os.environ["DIRECT_ROOT"])
        result = train(root, state=root / "runs/direct006/test")
        self.assertEqual(result["exact"], 32)
        self.assertLess(result["loss"], result["initial_loss"])
        predictions = json.loads((Path(result["checkpoint"]).parent / "predictions.json").read_text())
        self.assertEqual(len(predictions), 32)
        for row in predictions:
            self.assertEqual(row["words"], row["prediction"])

    def test_invalid_budget(self):
        from approaches.direct_ctc.facade import train

        with tempfile.TemporaryDirectory() as tmp, self.assertRaisesRegex(ValueError, "steps"):
            train(Path("."), state=Path(tmp), steps=0)
