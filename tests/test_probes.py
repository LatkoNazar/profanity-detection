import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from approaches.subword_ctc import facade
from tests.test_direct_ctc import project_root


class Probes(unittest.TestCase):
    def test_stack_alignment(self):
        root = project_root()
        plan = facade.probe_plan(root)
        self.assertEqual(plan, facade.probe_plan(root))
        self.assertEqual(len(plan), 1024)
        self.assertEqual(plan[0]["id"], "e0ab593c8786a6ce553401b865f9a486e12fb4ba7ea5dd40c3ae127e4a14f3be")
        self.assertEqual(sum(bool(row["words"]) for row in plan), 512)
        control = json.loads((root / "runs/direct007/validation.json").read_text())
        self.assertFalse({r["group"] for r in plan} & {r["group"] for r in control})
        with tempfile.TemporaryDirectory() as state:
            results = json.loads(subprocess.check_output([
                sys.executable, "-m", "approaches.subword_ctc", "--root", root,
                "--state", state, "--stacks", "--probe"]))
            self.assertEqual([r["width"] for r in results], [192, 256, 384, 512, 384, 256, 512])
            self.assertEqual(len({r["subset_sha256"] for r in results}), 1)
            for result in results:
                data = json.loads(Path(result["predictions"]).read_text())
                self.assertEqual([r["id"] for r in data["clips"]], [r["id"] for r in control])
                self.assertEqual(data["metrics"]["target_characters"], 235)
                self.assertGreater(data["training"][0]["update_ratio"], 0)
                self.assertGreater(data["effective_rank"], 1)
                self.assertGreater(data["cka"], 0)
            self.assertAlmostEqual(data["cka"], 1., places=4)
