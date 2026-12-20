import argparse
import json
from pathlib import Path

import numpy as np

from .facade import SERIES, calibrate, gate, diagnose, predict, probe_stacks, train

parser = argparse.ArgumentParser()
parser.add_argument("--root", type=Path, default=Path.cwd())
parser.add_argument("--state", type=Path)
parser.add_argument("--probe", action="store_true")
parser.add_argument("--gate", action="store_true")
parser.add_argument("--calibrate", metavar="TRAIN_RUN")
parser.add_argument("--stacks", action="store_true")
parser.add_argument("--diagnose", action="store_true")
parser.add_argument("--size", type=int, choices=SERIES)
parser.add_argument("--checkpoint", type=Path)
parser.add_argument("--features", type=Path)
args = parser.parse_args()
if args.calibrate:
    if args.stacks or args.size or args.diagnose or args.checkpoint or args.features or args.gate or args.probe:
        parser.error("use --calibrate alone")
    result = calibrate(args.root, state=args.state or args.root / "runs/direct018", training=args.calibrate)
elif args.gate:
    if args.stacks or args.size or args.diagnose or args.checkpoint or args.features:
        parser.error("use --gate alone or with --probe")
    result = gate(args.root, state=args.state or args.root / "runs/direct018", probe=args.probe)
elif args.stacks:
    if args.size or args.diagnose or args.checkpoint or args.features:
        parser.error("use --stacks alone or with --probe")
    result = probe_stacks(args.root, state=args.state or args.root / "runs/direct017", smoke=args.probe)
elif args.diagnose:
    if not args.size or args.probe or args.checkpoint or args.features:
        parser.error("use --diagnose with --size only")
    result = diagnose(args.root, state=args.state or args.root / "runs/direct016", size=args.size)
elif args.checkpoint or args.features:
    if not (args.checkpoint and args.features) or args.size or args.probe:
        parser.error("use --checkpoint with --features only")
    result = predict(np.load(args.features), checkpoint=args.checkpoint)
elif args.size:
    result = train(args.root, state=args.state or args.root / "runs/direct015",
                   size=args.size, probe=args.probe)
else:
    parser.error("provide --size or --checkpoint and --features")
print(json.dumps(result, ensure_ascii=False, indent=2))
