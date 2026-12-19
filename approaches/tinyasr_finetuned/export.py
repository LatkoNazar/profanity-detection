import argparse
import gzip
import hashlib
import re
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

import numpy as np

from approaches.tinyasr.facade import predict_weights
from . import fetch
from .internal import runtime


def _convert(python, upstream, checkpoint, step, folder):
    support = upstream / "train/support"
    for name in ("export_tzf2.py", "export_tzf.py", "fake_quant.py", "v5tok.py"):
        shutil.copyfile(support / name, folder / name)
    helper = folder / "export_tzf.py"
    helper.write_text("import os\n" + helper.read_text())
    script = folder / "convert.py"
    shutil.copyfile(runtime.__file__, script)
    pack = upstream / "checkpoints/float32/en-ru-uk"
    output = folder / "model.tzf"
    env = {k: v for k, v in os.environ.items() if not k.startswith("V5_") and k not in ("HEAD", "DROP_LANGS")}
    subprocess.run([python, script, checkpoint, pack, output, str(step)], env=env, check=True)
    compressed = folder / "model.tzf.gz"
    with output.open("rb") as source, compressed.open("wb") as dest:
        with gzip.GzipFile(filename="", fileobj=dest, mode="wb", mtime=0) as stream:
            shutil.copyfileobj(source, stream)
    return compressed


def export(run, *, upstream, cache, python):
    result = json.loads((run / "result.json").read_text())
    checkpoint = run / "exp/epoch-1.pt"
    if not result["run_id"] or result["end_step"] <= 0 or fetch.sha256(checkpoint) != result["checkpoint_sha256"]:
        raise ValueError("expected a verified checkpoint from a completed run")
    snapshot = (run / "snapshot.json").read_bytes()
    if hashlib.sha256(snapshot).hexdigest() != result.get("snapshot_sha256"):
        raise ValueError("training snapshot SHA-256 mismatch")
    manifest_sha256 = json.loads(snapshot).get("manifest_sha256")
    if not isinstance(manifest_sha256, str) or not re.fullmatch("[0-9a-f]{64}", manifest_sha256):
        raise ValueError("missing frozen manifest SHA-256 in training snapshot")
    if result["start_step"] >= result["end_step"] or result["base_sha256"] != fetch.FILES["checkpoints/float32/en-ru-uk/model.safetensors"]:
        raise ValueError("expected training from pinned TinyASR weights")
    fetch.verify(upstream)
    directory = cache / "finetuned"
    directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory) as temp:
        folder = Path(temp)
        compressed = _convert(python, upstream, checkpoint, result["end_step"], folder)
        digest = fetch.sha256(compressed)
        predict_weights(np.zeros((1, 16000), np.float32), cache=cache, weights=compressed, sha256=digest)
        metadata = {key: result[key] for key in ("run_id", "end_step", "checkpoint_sha256", "snapshot_sha256")}
        metadata.update(sha256=digest, upstream=fetch.REVISION, manifest_sha256=manifest_sha256)
        manifest = folder / "export.json"
        manifest.write_text(json.dumps(metadata, indent=2) + "\n")
        compressed.replace(directory / f"{digest}.tzf.gz")
        manifest.replace(directory / "export.json")
    return metadata


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--upstream", type=Path, default=Path("checkpoints/tinyasr"))
    parser.add_argument("--cache", type=Path, default=Path("runs/tinyasr"))
    parser.add_argument("--python", default=sys.executable)
    print(json.dumps(export(**vars(parser.parse_args())), indent=2))
