import hashlib
import json
import os
import subprocess
import sys
from collections import Counter
from itertools import groupby
from operator import itemgetter
from pathlib import Path

import numpy as np
import torch

from .model import checksum, digest, encoder, features


def select(root, baseline):
    from .balanced import label
    from .data import reviewed_rows

    counts = Counter()
    selected = []
    for row, review in reviewed_rows(root):
        counts[row["id"]] += 1
        if row["split"] == "dev" and (target := label(row, review)):
            selected.append(dict(row, **target))
    rows = [r for r in selected if counts[r["id"]] == 1]
    held = json.loads((baseline / "validation.json").read_text())
    for epoch in range(5):
        plan = json.loads((baseline / f"epoch-{epoch}.json").read_text())
        if checksum(plan["rows"]) != plan["sha256"]:
            raise ValueError("E11 plan changed")
        held.extend(plan["rows"])
    excluded = {value for r in held for value in (r["id"], r.get("pcm_sha256"), r["group"])}
    if any(r["id"] in excluded or r["group"] in excluded for r in rows):
        raise ValueError("dev overlap with E11 or 007")
    return rows


def prepare_dev(root, state, manifest_only):
    baseline = root / "runs/direct015/9f46bd1bb1704b56838c1ffe01b198a5/results"
    rows = select(root, baseline)
    state.mkdir(parents=True, exist_ok=True)
    manifest = state / "manifest.json"
    content = json.dumps(rows, ensure_ascii=False)
    if manifest.exists() and manifest.read_text() != content:
        raise ValueError("dev manifest changed")
    expected = "e2ef4b72f5d1aacb9739911ced502824b80898b871a2a27df46c2ca3304fa15e"
    if hashlib.sha256(content.encode()).hexdigest() != expected:
        raise ValueError("unexpected dev candidate")
    if not manifest.exists():
        manifest.write_text(content)
    if manifest_only:
        return rows
    return build(root, state, rows, baseline)


def metadata(root, state, rows, baseline):
    config = json.loads((baseline / "config.json").read_text())
    for key in ["validation", *(f"epoch-{i}" for i in range(5))]:
        if digest(baseline / f"{key}.json") != config[f"e04_{key}_sha256"]:
            raise ValueError(f"E11 {key} changed")
    sources = ["input/source.jsonl", "findings.jsonl", "missed/results.jsonl"]
    return dict(manifest_sha256=digest(state / "manifest.json"), weights=config["weights"],
                baseline=baseline.parent.name, baseline_sha256=digest(baseline / "config.json"),
                luna02={s: digest(root / "runs/luna02" / s) for s in sources},
                quality=Counter(r["quality"] for r in rows),
                positive_groups=sorted({r["group"] for r in rows if r["words"]}),
                encoder="TinyASR fbank-v1 CUDA equal frames batch <=16")


def fingerprints(state, rows):
    hashes = {}
    for row in rows:
        path = state / "features" / (row["id"] + ".npy")
        if not path.is_file():
            raise ValueError(f"missing dev cache feature {path}")
        values = np.load(path)
        if (values.dtype != np.float32 or values.ndim != 2 or not len(values)
                or values.shape[1] != 512 or not np.isfinite(values).all()):
            raise ValueError(f"invalid dev cache feature {path}")
        hashes[row["id"]] = digest(path)
    return dict(features=hashes, runtime_sha256=digest(state / "runtime.json"))


def build(root, state, rows, baseline):
    import tempfile

    info = metadata(root, state, rows, baseline)
    cache = state / "cache.json"
    if cache.exists():
        stored = json.loads(cache.read_text())
        if any(stored.get(key) != value for key, value in info.items()) or stored != {
                **info, **fingerprints(state, rows)}:
            raise ValueError("dev cache mismatch")
    else:
        if (state / "features").exists():
            raise ValueError("unverified dev cache")
        with tempfile.TemporaryDirectory(dir=state) as directory:
            work = Path(directory)
            (work / "pcm").mkdir()
            (work / "features").mkdir()
            decode(root, work / "pcm", rows)
            subprocess.run([root / "checkpoints/gpuenv/bin/python", "-m", __name__, root, work, info["weights"]],
                           check=True, env=dict(os.environ, OMP_NUM_THREADS="1"))
            info.update(fingerprints(work, rows))
            for name in ("features", "runtime.json"):
                (work / name).rename(state / name)
            cache.write_text(json.dumps(info))
    return [dict(r, path=str(state / "features" / (r["id"] + ".npy"))) for r in rows]


def decode(root, state, rows):
    from .data import read_group, read_pcm

    key = itemgetter("shard", "rg")
    for (shard, rg), subset in groupby(sorted(rows, key=key), key):
        table = read_group(root, shard, rg)
        for row in subset:
            np.save(state / row["id"], read_pcm(root, row, table))


@torch.no_grad()
def extract(root, state, weights):
    from lhotse import Fbank

    model = encoder(root / "checkpoints", weights).cuda()
    bank = Fbank()
    paths = sorted((state / "pcm").glob("*.npy"), key=lambda p: (p.stat().st_size, p.name))
    inputs = ((p, torch.from_numpy(bank.extract(np.load(p), 16000))) for p in paths)
    errors = {}
    for index, (length, group) in enumerate(groupby(inputs, key=lambda item: len(item[1]))):
        items = list(group)
        for offset in range(0, len(items), 16):
            batch = items[offset:offset + 16]
            frames = torch.stack([x for _, x in batch]).cuda()
            lengths = torch.full((len(batch),), length, device="cuda")
            values, sizes = model.forward_encoder(frames, lengths)
            for (audio, _), value, size in zip(batch, values.cpu(), sizes.tolist(), strict=True):
                value = value[:size]
                if index % 40 == 0 and audio == items[0][0]:
                    reference = features(model, np.load(audio)).cpu()
                    if value.shape != reference.shape or not (value - reference).norm() < .01 * reference.norm():
                        raise ValueError(f"dev feature mismatch {audio.stem}")
                    errors[audio.stem] = ((value - reference).norm() / reference.norm()).item()
                np.save(state / "features" / audio.name, value.numpy())
    runtime = dict(gpu=torch.cuda.get_device_name(), torch=str(torch.__version__), cuda=torch.version.cuda,
                   relative_errors=errors)
    (state / "runtime.json").write_text(json.dumps(runtime))


if __name__ == "__main__":
    extract(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
