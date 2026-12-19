import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from approaches.tinyasr_finetuned.tune import main


class TuningTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / "tuning"
        self.args = ["--dataset", str(self.root), "--output", str(self.out),
                     "--upstream", str(self.root), "--state", str(self.root / "state")]

    def test_plan_is_offline_and_bounded(self):
        main(self.args)
        plan = json.loads((self.out / "plan.json").read_text())
        self.assertEqual(8, len(plan["candidates"]))
        self.assertEqual(2048, plan["reserve_mib"])
        self.assertFalse((self.root / "state").exists())
        with self.assertRaises(FileExistsError):
            main(self.args)
        with self.assertRaises(SystemExit):
            main(self.args + ["--measure-steps", "1000000"])

    def execute(self, *args):
        model = self.root / "checkpoints/float32/en-ru-uk/model.safetensors"
        model.parent.mkdir(parents=True)
        model.write_bytes(b"original")
        snapshot = dict(parent_sha256=None)
        if "--parent" in args:
            parent = Path(args[args.index("--parent") + 1])
            (parent / "exp").mkdir(parents=True)
            (parent / "exp/epoch-1.pt").write_bytes(b"weights")
            metadata = dict(dev_sha256="dev", manifest_sha256="manifest")
            prior = json.dumps(dict(metadata, train_ids=["id"])).encode()
            (parent / "snapshot.json").write_bytes(prior)
            snapshot.update(metadata, parent_sha256=hashlib.sha256(prior).hexdigest())
            result = dict(snapshot_sha256=snapshot["parent_sha256"], end_step=2000, run_id="previous",
                          base_sha256=hashlib.sha256(b"original").hexdigest(),
                          checkpoint_sha256=hashlib.sha256(b"weights").hexdigest())
            (parent / "result.json").write_text(json.dumps(result))
        (self.root / "snapshot.json").write_text(json.dumps(snapshot))
        script = self.root / "fixture.py"
        script.write_text("""
import json, sys, time
from pathlib import Path
args = sys.argv[1:]
out = Path(args[args.index("--output")+1])
out.mkdir()
if "--profile-warmup" not in args:
    (out / "args.json").write_text(json.dumps(args))
    sys.exit()
d = int(args[args.index("--max-duration")+1])
if d == 176:
    sys.exit("torch.OutOfMemoryError: CUDA out of memory.")
if d == 177:
    sys.exit("missing file")
if d == 178:
    time.sleep(20)
profile = dict(audio_seconds=float("nan") if d == 179 else d, elapsed_seconds=2, peak_mib=22000 if d < 160 else 23000,
               total_mib=24576, gpu="fixture")
(out / "profile.json").write_text(json.dumps(profile))
""")
        popen = subprocess.Popen

        def launch(cmd, *positional, **kwargs):
            if cmd[1:3] == ["-m", "approaches.tinyasr_finetuned.train"]:
                cmd = [cmd[0], script, *cmd[3:]]
            return popen(cmd, *positional, **kwargs)

        with patch("subprocess.Popen", launch):
            main(self.args + ["--execute", "--workers", "1", "--train-steps", "7", *args])

    def test_select_and_restart(self):
        parent = str(self.root / "previous")
        self.execute("--durations", "176", "128", "144", "160", "--parent", parent)
        report = json.loads((self.out / "report.json").read_text())
        self.assertEqual(["oom", "safe", "safe", "over_budget"],
                         [attempt["status"] for attempt in report["attempts"]])
        self.assertEqual(72, report["winner"]["throughput"])
        args = json.loads((self.out / "training/args.json").read_text())
        self.assertEqual("previous", report["parent"])
        self.assertEqual(parent, args[args.index("--parent") + 1])
        self.assertNotIn("--profile-warmup", args)
        self.assertEqual("144", args[args.index("--max-duration") + 1])
        self.assertEqual("7", args[args.index("--steps") + 1])
        self.assertEqual(str(self.root), args[args.index("--dataset") + 1])
        self.assertEqual(1, len(list((self.root / "state/artifacts").rglob("report.json"))))

    def test_no_safe_candidate(self):
        with self.assertRaisesRegex(RuntimeError, "No candidate"):
            self.execute("--durations", "176", "160")
        report = json.loads((self.out / "report.json").read_text())
        self.assertIsNone(report["winner"])
        self.assertFalse((self.out / "training").exists())

    def test_non_oom_failure_aborts_after_valid_probe(self):
        with self.assertRaisesRegex(RuntimeError, "probe-1.log"):
            self.execute("--durations", "128", "177", "144")
        report = json.loads((self.out / "report.json").read_text())
        self.assertEqual(["safe", "failed"], [row["status"] for row in report["attempts"]])
        self.assertFalse((self.out / "training").exists())

    def test_timeout(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            self.execute("--durations", "178", "--timeout", "1")
        self.assertFalse((self.out / "training").exists())

    def test_invalid_telemetry(self):
        with self.assertRaisesRegex(ValueError, "audio_seconds"):
            self.execute("--durations", "179")
        self.assertFalse((self.out / "training").exists())
