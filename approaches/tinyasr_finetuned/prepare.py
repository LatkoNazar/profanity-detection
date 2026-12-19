import argparse
from pathlib import Path

from .internal.data import prepare


def main(argv=None):
    parser = argparse.ArgumentParser()
    for name in ("root", "manifest", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--limit", type=int, default=64)
    parser.add_argument("--parent", type=Path)
    prepare(**vars(parser.parse_args(argv)))


if __name__ == "__main__":
    main()
