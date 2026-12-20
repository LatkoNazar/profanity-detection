import hashlib
import json
import os
import subprocess
from pathlib import Path
from time import perf_counter, time

import numpy as np

from shared.tracking.facade import create_run
from shared.training.facade import digest


HASHES = {
    "config": "2cb77b6dd25e9240f48208808cff026deb6bd650a4896ff0da2c607288a7038d",
    "validation": "c1d8b0f5711994656b3e1771dd787c90acca431bd45bd2b5b7c67f60b30630db",
    "vocabulary": "82efa5be9f4d3e28df54857d6f62ac3c0590c9bafde6b22ff57d9830d4d326e6",
    "epoch-0": "4e5edda003c2664b0c53449aeec20c943461e76b5d8c58c26fd5f78d6e37061c",
    "epoch-1": "486d1f82c3fe7ced6c97a44dea39ed1690b61b2a966b75066501d59b103b9959",
    "epoch-2": "d7b32da797b0a555f1934cd0024bd055b195fbe3ebada70825a1013d79590cdc",
    "epoch-3": "4aa2b1f295c1d65ab076d1f760ed9c8862dbd406aa4e5d566e3ad50046f8e023",
    "epoch-4": "1b06863d8aef2f559860e96afc56af7cddce80d011a0b90d9fc641ac4c795c84",
}
INDEX = "16c40a3d3397370b037cc7d3acc5bb5293be70f5fbfb82936a8009a510a94ca1"


def checked(path, expected):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"changed input {path}")
    return data


def prepare(root, folder, source, series, probe):
    inputs = root / "runs/direct008"
    index = checked(inputs / "cache.sha256", INDEX)
    checked(root / "runs/direct007/validation.json", HASHES["validation"])
    for key, expected in HASHES.items():
        name = key + ".json"
        (folder / name).write_bytes(checked(source / name, expected))
    config = json.loads((folder / "config.json").read_text())
    cache = inputs / "e04" / config["cache"]
    checks = {root / path: value for value, path in
              (line.split() for line in index.decode().splitlines())}
    if probe:
        path = folder / "epoch-0.json"
        plan = json.loads(path.read_text())
        plan["rows"] = plan["rows"][:8]
        plan["sha256"] = digest(plan["rows"])
        path.write_text(json.dumps(plan))
        config.update(epochs=1, positives=sum(bool(r["words"]) for r in plan["rows"]))
        for epoch in range(1, 5):
            (folder / f"epoch-{epoch}.json").unlink()
    rows = json.loads((folder / "validation.json").read_text())
    for epoch in range(config["epochs"]):
        rows.extend(json.loads((folder / f"epoch-{epoch}.json").read_text())["rows"])
    paths = {cache / (r.get("pcm_sha256", r["id"]) + ".npy") for r in rows}
    if not probe and paths != checks.keys():
        raise ValueError("E04 feature set mismatch")
    for path in paths:
        checked(path, checks[path])
    config.update(series=series, probe=probe, cache_sha256=INDEX, source=str(source),
                  training_clips_per_epoch=8 if probe else 6552,
                  **{"e04_" + k + "_sha256": v for k, v in HASHES.items()})
    (folder / "config.json").write_text(json.dumps(config))
    return cache, config


def compare_head(root, state, config, data, seed, lr, *, runner, setup=None):
    if config.keys() - {"device", "series", "probe"} or type(config.get("probe", False)) is not bool:
        raise ValueError("invalid E04 comparison options")
    if seed != 42 or lr != .001 or config.get("device", "cuda") != "cuda":
        raise ValueError("E04 comparison requires CUDA, seed 42 and lr 0.001")
    from mlflow.entities import Metric

    start = perf_counter()
    series = config["series"]
    probe = config.get("probe", False)
    source = Path(data) if data else root / "runs/direct008/e04/d1bc07bb875a48019d2369748bfb410d/results"
    client, run = create_run(state, "ctc-heads", {"purpose": ("probe-" if probe else "") + series})
    folder = Path(state).resolve() / run / "results"
    try:
        folder.mkdir(parents=True)
        cache, options = prepare(root, folder, source, series, probe)
        if setup:
            options.update(setup(root, folder, source))
            (folder / "config.json").write_text(json.dumps(options))
        for key, value in options.items():
            client.log_param(run, key, value)
        base = root.resolve() / "checkpoints"
        subprocess.run([base / "gpuenv/bin/python", "-m", runner, base, folder, cache],
                       check=True, env=dict(os.environ, OMP_NUM_THREADS="1"))
        history = json.loads((folder / "history.json").read_text())
        for row in history:
            client.log_batch(run, metrics=[Metric(k, v, int(time()*1000), row["epoch"])
                                           for k, v in row.items() if v is not None])
        stats = json.loads((folder / "benchmark.json").read_text())
        for key, value in stats.items():
            if isinstance(value, str):
                client.log_param(run, key, value)
            else:
                client.log_metric(run, key, value)
        client.log_artifacts(run, str(folder))
        seconds = perf_counter() - start
        client.log_metric(run, "total_seconds", seconds)
        client.set_terminated(run)
        return dict(run_id=run, checkpoint=str(folder / f"head-{len(history)-1}.pt"),
                    predictions=str(folder / "predictions.json"), total_seconds=seconds,
                    **stats, **history[-1])
    except BaseException:
        client.set_terminated(run, status="FAILED")
        raise


def benchmark(head, features):
    import torch

    cpu = next(s.split(":")[1].strip() for s in Path("/proc/cpuinfo").read_text().splitlines()
               if s.startswith("model name"))
    inputs = torch.from_numpy(features[:64])[None]
    head.cpu().eval()
    with torch.inference_mode():
        for _ in range(100):
            head(inputs)
        samples = []
        for _ in range(1000):
            start = perf_counter()
            head(inputs)
            samples.append((perf_counter() - start) * 1000)
    return dict(cpu=cpu, threads=torch.get_num_threads(), frames=inputs.shape[1],
                warmup=100, samples=len(samples), scope="head forward, batch 1",
                parameters=sum(p.numel() for p in head.parameters()),
                weight_bytes=sum(p.numel()*p.element_size() for p in head.parameters()),
                p50_ms=np.percentile(samples, 50), p95_ms=np.percentile(samples, 95))
