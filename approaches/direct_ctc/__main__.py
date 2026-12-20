import argparse
import json
from pathlib import Path

from .facade import train

parser = argparse.ArgumentParser()
parser.add_argument("--root", type=Path, default=Path.cwd())
mode = parser.add_mutually_exclusive_group()
mode.add_argument("--steps", type=int, default=500)
mode.add_argument("--epochs", type=int)
mode.add_argument("--v2", choices=["probe", "e04", "probe-e05", "e05"])
mode.add_argument("--e06", nargs=2, type=Path, metavar=("E04", "E05"))
mode.add_argument("--e07", type=Path, metavar="E04")
mode.add_argument("--e08", action="store_true")
parser.add_argument("--probe", action="store_true")
parser.add_argument("--state", type=Path)
parser.add_argument("--seed", type=int, default=42)
parser.add_argument("--device", choices=["cpu", "cuda"])
args = parser.parse_args()
if (args.probe or args.state) and not args.e08:
    parser.error("--probe and --state require --e08")
if args.e08:
    result = train(args.root, state=args.state or args.root / "runs/direct012", seed=args.seed,
                   config=dict(series="e08", probe=args.probe, device=args.device or "cuda"))
    print(json.dumps(result, indent=2))
    raise SystemExit
if args.device == "cuda" and not args.v2:
    parser.error("--device cuda requires --v2")
if args.e07:
    from .internal.audit import run

    print(json.dumps(run(args.root, args.e07), indent=2))
    raise SystemExit
if args.e06:
    from .internal.rescore import compare

    print(json.dumps(compare(args.root, args.e06), indent=2))
    raise SystemExit
if args.v2:
    folder = "probe-cuda" if args.v2 == "probe" and args.device == "cuda" else args.v2
    series = "direct009" if args.v2.endswith("e05") else "direct008"
    result = train(args.root, state=args.root / "runs" / series / folder, seed=args.seed,
                   config=dict(series=args.v2, device=args.device or "cpu"))
elif args.epochs is not None:
    result = train(args.root, state=args.root / "runs/direct007", seed=args.seed,
                   config=dict(epochs=args.epochs), lr=0.001)
else:
    result = train(args.root, state=args.root / "runs/direct006", steps=args.steps, seed=args.seed)
print(json.dumps(result, indent=2))
if not args.v2 and args.epochs is None and result["exact"] != 32:
    raise SystemExit("Incomplete memorization. Inspect predictions.json before scaling.")
