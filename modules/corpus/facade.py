import argparse
from pathlib import Path

from .internal.windows import assemble as _assemble


def build(root: Path, output: Path):
    return _assemble(Path(root), Path(output))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(build(args.root, args.output))
