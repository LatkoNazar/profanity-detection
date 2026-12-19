from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from approaches.tinyasr_finetuned.facade import predict


class FineTunedRuntimeTests(unittest.TestCase):
    def test_requires_explicit_export(self):
        with TemporaryDirectory() as directory:
            with self.assertRaisesRegex(FileNotFoundError, "export"):
                predict(np.zeros((1, 16000), np.float32), state=None, cache=Path(directory))

    def test_refuses_corrupted_upstream(self):
        from approaches.tinyasr_finetuned.fetch import verify

        with TemporaryDirectory() as directory:
            pack = Path(directory) / "checkpoints/float32/en-ru-uk"
            pack.mkdir(parents=True)
            (pack / "config.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                verify(Path(directory))

    def test_export_rejects_changed_checkpoint_before_invoking_trainer_python(self):
        from approaches.tinyasr_finetuned.export import export

        with TemporaryDirectory() as directory:
            run = Path(directory)
            (run / "exp").mkdir()
            (run / "exp/epoch-1.pt").write_bytes(b"changed")
            (run / "result.json").write_text('{"run_id":"test","end_step":1,"checkpoint_sha256":"bad"}')
            with self.assertRaisesRegex(ValueError, "checkpoint"):
                export(run, upstream=run, cache=run, python="missing")
            self.assertFalse((run / "finetuned").exists())

    def test_rejects_damaged_export_and_baseline_substitution(self):
        import json
        import os

        if not os.getenv("TINYASR_CACHE"):
            self.skipTest("requires local TinyASR files")
        baseline = Path(os.environ["TINYASR_CACHE"]).resolve()
        with TemporaryDirectory() as directory:
            cache = Path(directory)
            for name in ("tinyasr.wasm", "silero_vad.onnx.gz"):
                (cache / name).symlink_to(baseline / name)
            folder = cache / "finetuned"
            folder.mkdir()
            for sha256, message in (
                ("f" * 64, "SHA-256"),
                ("5215d4e6c90b9c119f1267862d83833ba5b6ea9c28c5df4ebefe4265e26f2f53", "baseline"),
            ):
                manifest = dict(run_id="test", end_step=1001, checkpoint_sha256="a" * 64, sha256=sha256)
                (folder / "export.json").write_text(json.dumps(manifest))
                (folder / f"{sha256}.tzf.gz").symlink_to(baseline / "en-ru-uk.tzf.gz")
                with self.assertRaisesRegex(ValueError, message):
                    predict(np.zeros((1, 16000), np.float32), state=None, cache=cache)

    def test_export_refuses_changed_training_snapshot(self):
        import hashlib
        import json
        from approaches.tinyasr_finetuned.export import export

        with TemporaryDirectory() as directory:
            run = Path(directory)
            (run / "exp").mkdir()
            (run / "exp/epoch-1.pt").write_bytes(b"weights")
            (run / "snapshot.json").write_text("{}")
            metadata = dict(run_id="test", start_step=1000, end_step=1001,
                            checkpoint_sha256=hashlib.sha256(b"weights").hexdigest(),
                            snapshot_sha256="a" * 64)
            (run / "result.json").write_text(json.dumps(metadata))
            with self.assertRaisesRegex(ValueError, "snapshot"):
                export(run, upstream=run, cache=run, python="missing")
            self.assertFalse((run / "finetuned").exists())
