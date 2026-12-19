import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf


class AdaptationTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.output = self.root / "out"
        self.cmd = [sys.executable, "-m", "approaches.tinyasr_finetuned.train",
                    "--dataset", str(self.root), "--output", str(self.output),
                    "--upstream", str(self.root), "--steps", "3"]
        self.snapshot = {"parent_sha256": None, "manifest_sha256": "reference"}
        for index, split in enumerate(("train", "dev")):
            pcm = np.full(16000, index + 1, dtype="<i2")
            uid = hashlib.sha256(pcm).hexdigest()
            sf.write(self.root / f"{uid}.flac", pcm, 16000)
            row = dict(id=uid, group=split, text="Привіт!", audio=f"{uid}.flac", lang="uk")
            data = json.dumps(row).encode()
            (self.root / f"{split}.jsonl").write_bytes(data)
            self.snapshot[f"{split}_sha256"] = hashlib.sha256(data).hexdigest()
            if split == "train":
                self.snapshot["train_ids"] = [uid]
        (self.root / "snapshot.json").write_text(json.dumps(self.snapshot))
        (self.root / "train").mkdir()
        (self.root / "train/run.py").write_text("import sys\nprint(sys.argv)")
        model = self.root / "checkpoints/float32/en-ru-uk/model.safetensors"
        model.parent.mkdir(parents=True)
        model.write_bytes(b"fixture")

    def test_plan(self):
        plan = subprocess.check_output(self.cmd, text=True)
        self.assertIn("--dry-run", plan)
        self.assertIn("1003", plan)
        mix = json.loads((self.output / "mix.json").read_text())
        self.assertEqual(2, len(mix))
        cut = json.loads(Path(next(iter(mix))).read_text())
        self.assertEqual("Привіт!", cut["supervisions"][0]["text"])
        self.assertEqual(16000, cut["recording"]["num_samples"])
        self.assertNotEqual(cut["id"], json.loads((self.output / "dev.jsonl").read_text())["id"])
        self.assertNotEqual(0, subprocess.run(self.cmd, capture_output=True).returncode)

    def test_overlapping_sources(self):
        path = self.root / "dev.jsonl"
        path.write_bytes(path.read_bytes().replace(b'"dev"', b'"train"'))
        self.snapshot["dev_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        (self.root / "snapshot.json").write_text(json.dumps(self.snapshot))
        result = subprocess.run(self.cmd, capture_output=True, text=True)
        self.assertIn("overlapping sources", result.stderr)

    def test_increment_requires_matching_parent(self):
        self.snapshot["parent_sha256"] = "missing"
        (self.root / "snapshot.json").write_text(json.dumps(self.snapshot))
        result = subprocess.run(self.cmd, capture_output=True, text=True)
        self.assertIn("requires --parent", result.stderr)

    def test_unusable_singleton_fails_before_launch(self):
        support = self.root / "train/support"
        support.mkdir()
        stub = support / "v5tok.py"
        for index, tokens in enumerate(("[2]", "[4] * 23")):
            with self.subTest(tokens=tokens):
                stub.write_text("class Tokenizer:\n    def __init__(self, path): pass\n"
                                f"    def encode(self, text, language): return {tokens}\n")
                cmd = self.cmd + ["--check-tokenizer", "--output", str(self.root / str(index))]
                result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
                self.assertNotEqual(0, result.returncode)
                self.assertIn("No usable training cut", result.stderr)
                self.assertNotIn("--dry-run", result.stdout)
