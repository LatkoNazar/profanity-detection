import argparse
import json

from .internal.experiment import execute as _execute


def train(manifest, state, *, limit=64, epochs=5, seed=42, fresh=False, dry_run=False):
    return _execute(manifest, state, limit, epochs, seed, fresh, dry_run)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Train a weak-label speech pilot on CPU")
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--state", required=True)
    parser.add_argument("--limit", type=int, default=64, help="new training clips, 0 for all")
    parser.add_argument("--epochs", type=int, default=5)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--fresh", action="store_true", help="ignore parent weights and seen IDs")
    parser.add_argument("--dry-run", action="store_true", help="validate and preview selection")
    print(json.dumps(train(**vars(parser.parse_args())), indent=2))
