import hashlib
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from shared.audio.facade import read_clip, record


class AudioTest(unittest.TestCase):
    @patch("subprocess.run")
    def test_record_and_crop(self, capture):
        pcm = np.zeros(32000, dtype="<i2")
        pcm[8000] = 16384
        capture.return_value.stdout = pcm.tobytes()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "mic.wav"
            record(path, seconds=2)
            self.assertEqual(0, path.stat().st_mode & 0o077)
            clip = read_clip(path, hashlib.sha256(pcm).hexdigest())
            self.assertEqual(np.float32, clip.dtype)
            self.assertEqual((16000,), clip.shape)
            self.assertEqual(0.5, clip[0])
            with self.assertRaises(FileExistsError):
                record(path)
            capture.assert_called_once()
            self.assertEqual("arecord", capture.call_args.args[0][0])
            path.unlink()
            capture.side_effect = subprocess.CalledProcessError(1, "arecord")
            with self.assertRaises(subprocess.CalledProcessError):
                record(path)
            self.assertFalse(path.exists())
