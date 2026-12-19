import argparse
import json

from approaches.cnn.facade import train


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
