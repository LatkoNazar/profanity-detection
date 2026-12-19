import argparse
import json
from pathlib import Path

from .facade import train

parser = argparse.ArgumentParser()
parser.add_argument("--root", type=Path, default=Path.cwd())
mode = parser.add_mutually_exclusive_group()
mode.add_argument("--steps", type=int, default=500)
mode.add_argument("--epochs", type=int)
parser.add_argument("--seed", type=int, default=42)
args = parser.parse_args()
if args.epochs is not None:
    result = train(args.root, state=args.root / "runs/direct007", seed=args.seed,
                   config=dict(epochs=args.epochs), lr=0.001)
else:
    result = train(args.root, state=args.root / "runs/direct006", steps=args.steps, seed=args.seed)
print(json.dumps(result, indent=2))
if args.epochs is None and result["exact"] != 32:
    raise SystemExit("Incomplete memorization. Inspect predictions.json before scaling.")
