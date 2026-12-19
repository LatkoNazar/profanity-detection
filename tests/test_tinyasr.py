import os
from pathlib import Path
import unittest
from tempfile import TemporaryDirectory

import numpy as np

from approaches.tinyasr.facade import predict
from modules.corpus.facade import contains_core


class TinyAsrTests(unittest.TestCase):
    @unittest.skipUnless(os.getenv("TINYASR_CACHE"), "requires local TinyASR files and Node.js")
    def test_silent_clips_preserve_order_and_count(self):
        results = predict(np.zeros((2, 16000), np.float32), state=None, cache=Path(os.environ["TINYASR_CACHE"]))
        self.assertEqual(results, [{"label": 0, "text": "", "model_id": "27a9038d667b49350b529dfcadb45c210f98be75"}] * 2)

    def test_lexicon_matches_any_core_word(self):
        self.assertTrue(contains_core("Ой, бляха, ХУЯ!"))
        self.assertFalse(contains_core("Ой, бляха, роблять..."))

    def test_reject_partial_frame(self):
        with self.assertRaisesRegex(ValueError, "16000"):
            predict(np.zeros((1, 15999), np.float32), state=None, cache=None)

    def test_missing_and_corrupt_cache_require_explicit_download(self):
        clips = np.zeros((1, 16000), np.float32)
        with TemporaryDirectory() as tmp:
            cache = Path(tmp)
            with self.assertRaisesRegex(FileNotFoundError, "--download"):
                predict(clips, state=None, cache=cache)
            self.assertFalse(list(cache.iterdir()))
            (cache / "tinyasr.wasm").write_bytes(b"corrupt")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                predict(clips, state=None, cache=cache)
