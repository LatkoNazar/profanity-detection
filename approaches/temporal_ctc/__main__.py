import argparse
import json
from pathlib import Path

from .facade import train

parser = argparse.ArgumentParser()
parser.add_argument("--root", type=Path, default=Path.cwd())
parser.add_argument("--state", type=Path)
parser.add_argument("--probe", action="store_true")
args = parser.parse_args()
result = train(args.root, state=args.state or args.root / "runs/direct013",
               config=dict(probe=args.probe))
print(json.dumps(result, indent=2))
