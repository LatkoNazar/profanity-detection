import json
import unittest
from unittest.mock import patch

from approaches.tinyasr_finetuned import fetch, train
from tests import test_asr_train


class ProfileTest(unittest.TestCase):
    setUp = test_asr_train.AdaptationTest.setUp

    def test_probe_runs_isolated_recipe_without_promoting_weights(self):
        recipe = self.root / "train"
        for folder in ("recipes", "zipformer_v9a", "support"):
            (recipe / folder).mkdir()
        (recipe / "recipes/zipformer_tdt.json").write_text('{"args": {}}')
        (recipe / "checkpoint.py").touch()
        (recipe / "support/v5tok.py").write_text(
            "class Tokenizer:\n    def __init__(self, path): pass\n"
            "    def encode(self, text, language): return [100]\n")
        (recipe / "run.py").write_text("""
import json, subprocess, sys
from pathlib import Path
root = Path(__file__).parent
assert json.loads((root / "recipes/zipformer_tdt.json").read_text())["args"]["num-workers"] == 4
subprocess.run([sys.executable, root / "zipformer_v9a/train.py"], check=True)
""")
        (recipe / "zipformer_v9a/train.py").write_text("""
import argparse
from types import SimpleNamespace
from pathlib import Path
import time
clock = 0
time.perf_counter = lambda: clock
cuda = SimpleNamespace(synchronize=lambda: None, get_device_name=lambda: 'test',
                       max_memory_reserved=lambda: 500 << 20, memory_reserved=lambda: 300 << 20,
                       mem_get_info=lambda: (600 << 20, 1024 << 20))
torch = SimpleNamespace(cuda=cuda)
params = SimpleNamespace(exp_dir=Path(__file__).parents[2] / "exp")
def batches():
    global clock
    for duration in [50, 2, 3]:
        clock += 1
        yield {"supervisions": {"cut": [SimpleNamespace(duration=duration)]}}
    raise AssertionError
def run(train_dl):
    global clock
    for batch_idx, batch in enumerate(train_dl):
        clock += 2
        if batch_idx == 0:
            clock += 100

    loss_value = tot_loss["loss"] / tot_loss["frames"]
run(batches())
""")
        with patch.object(fetch, "FILES", {}):
            train.main(self.cmd[3:] + ["--execute", "--workers", "4", "--profile-warmup", "1"])
        self.assertEqual(json.loads((self.output / "profile.json").read_text()),
                         dict(gpu="test", elapsed_seconds=6, audio_seconds=5, peak_mib=624, total_mib=1024))
        self.assertFalse((self.output / "result.json").exists())

    def test_planned_workers_match_execution_without_changing_upstream(self):
        config = self.root / "train/recipes/zipformer_tdt.json"
        config.parent.mkdir()
        config.write_text('{"args": {"num-workers": 8}}')
        (self.root / "train/run.py").write_text("""
import json, sys
from pathlib import Path
path = Path(sys.argv[sys.argv.index('--config') + 1])
assert json.loads(path.read_text())["args"]["num-workers"] == 2
""")
        train.main(self.cmd[3:] + ["--workers", "2"])
        self.assertEqual(json.loads(config.read_text())["args"]["num-workers"], 8)
