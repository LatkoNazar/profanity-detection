import argparse
import sys
from pathlib import Path

from .internal.launcher import launch


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--state", type=Path, default=Path("runs/asr"))
    parser.add_argument("--upstream", "--tinyasr-root", type=Path, default=Path("checkpoints/tinyasr"))
    parser.add_argument("--icefall-root", type=Path, default=Path("checkpoints/icefall"))
    parser.add_argument("--parent", type=Path)
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--steps", type=int, default=1)
    parser.add_argument("--max-duration", type=int, default=32)
    parser.add_argument("--check-tokenizer", action="store_true", help="Check training eligibility during dry runs")
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args(argv)
    if args.steps < 1 or args.max_duration < 1:
        parser.error("steps and max-duration must be positive")
    launch(args)


if __name__ == "__main__":
    main()
