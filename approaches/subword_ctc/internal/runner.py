import json
import sys
from pathlib import Path

from approaches.direct_ctc.facade import run_head
from approaches.temporal_ctc.facade import temporal_head
from .codec import load


if __name__ == "__main__":
    base, folder, cache = map(Path, sys.argv[1:])
    config = json.loads((folder / "config.json").read_text())
    run_head(base, folder, cache, temporal_head, load(folder, config["tokenizer_sha256"]))
