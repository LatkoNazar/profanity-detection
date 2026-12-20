import argparse
import json
from pathlib import Path

from .facade import BuildConfig, build


def main():
    parser = argparse.ArgumentParser(description="Verify local labels and build dataset v3")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--frozen", action="store_true")
    parser.add_argument("--model", default=BuildConfig.model)
    report = build(BuildConfig(**vars(parser.parse_args())))
    print(json.dumps(dict(output=str(report.output), counts=report.counts)))


if __name__ == "__main__":
    main()
