import argparse
import json
import sys
from itertools import product
from pathlib import Path


def main(argv=None):
    parser = argparse.ArgumentParser(description="Plan or benchmark TinyASR training batches")
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--state", type=Path, default=Path("runs/asr"))
    parser.add_argument("--upstream", type=Path, default=Path("checkpoints/tinyasr"))
    parser.add_argument("--icefall-root", type=Path, default=Path("checkpoints/icefall"))
    parser.add_argument("--parent", type=Path)
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--durations", nargs="+", type=int, default=[128, 144, 160, 176])
    parser.add_argument("--workers", nargs="+", type=int, default=[1, 4])
    parser.add_argument("--reserve-mib", type=int, default=2048)
    parser.add_argument("--warmup", type=int, default=5)
    parser.add_argument("--measure-steps", type=int, default=20)
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--train-steps", type=int)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args(argv)
    if not (1 <= args.warmup <= 20 and 1 <= args.measure_steps <= 80 and 1 <= args.timeout <= 3600):
        parser.error("expected 1..20 warmup, 1..80 measured steps and 1..3600 seconds per probe")
    if args.reserve_mib < 0 or (args.train_steps is not None and args.train_steps < 1):
        parser.error("expected nonnegative reserve and positive training steps")
    if min(args.durations) < 1 or not 1 <= min(args.workers) <= max(args.workers) <= 16:
        parser.error("expected positive durations and 1..16 workers")
    if len(args.durations) * len(args.workers) > 32:
        parser.error("at most 32 probes")
    candidates = [dict(max_duration=d, workers=w)
                  for d, w in dict.fromkeys(product(args.durations, args.workers))]
    plan = dict(dataset=args.dataset.resolve(), parent=args.parent.resolve() if args.parent else None,
                candidates=candidates, reserve_mib=args.reserve_mib, warmup=args.warmup,
                measure_steps=args.measure_steps, timeout=args.timeout, train_steps=args.train_steps)
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / "plan.json").write_text(json.dumps(plan, default=str, indent=2))
    if args.execute:
        from .internal.tuning import tune
        tune(args, candidates)
    else:
        print((args.output / "plan.json").read_text())


if __name__ == "__main__":
    main()
