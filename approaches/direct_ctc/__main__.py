import argparse
import json
from pathlib import Path

from .facade import train

parser = argparse.ArgumentParser()
parser.add_argument("--root", type=Path, default=Path.cwd())
parser.add_argument("--steps", type=int, default=500)
args = parser.parse_args()
result = train(args.root, state=args.root / "runs/direct006", steps=args.steps)
print(json.dumps(result, indent=2))
if result["exact"] != 32:
    raise SystemExit("Incomplete memorization. Inspect predictions.json before scaling.")
