import argparse
from pathlib import Path

from .internal.windows import assemble as _assemble


def contains_core(text: str) -> bool:
    from .internal.terms import annotate

    return annotate(dict(reference="", hypothesis=text, words=[]))["category"] == "core"


def build(root: Path, output: Path):
    return _assemble(Path(root), Path(output))


def sync(root: Path, shards=None):
    from .internal.acquisition import acquire

    acquire(Path(root), shards)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, help="Build or extend the manifest here")
    parser.add_argument("--sync", action="store_true", help="Download and index pinned UK/RU shards first")
    parser.add_argument("--shards", type=int, help="Limit sync to the first N shards by size")
    args = parser.parse_args()
    if args.shards is not None and (not args.sync or args.shards < 1):
        parser.error("--shards requires --sync and a positive count")
    if args.sync:
        sync(args.root, args.shards)
    elif not args.output:
        parser.error("specify --sync, --output, or both")
    if args.output:
        print(build(args.root, args.output))
