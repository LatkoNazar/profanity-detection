import json
import os
import subprocess
from time import perf_counter

import numpy as np

from shared.tracking.facade import create_run
from .balanced import checksum, dataset, plan_epoch
from .data import read_pcm
from .model import BALANCED_ALPHABET, digest


def train_balanced(root, state, config, data, seed, lr):
    start = perf_counter()
    base = root.resolve() / "checkpoints"
    state = state.resolve()
    weights = digest(base / "tinyasr/checkpoints/float32/en-ru-uk/model.safetensors")
    full = dataset(root)
    if data is None:
        data = full
        counts = (len(full["positive"]), sum(r["quality"] == "agreed" for r in full["positive"]),
                  len(full["negative"]))
        if counts != (746, 150, 129018):
            raise ValueError(f"unexpected positive, agreed, negative counts {counts}")
    else:
        for key in ("positive", "negative", "validation"):
            valid = {r["id"]: r for r in full[key]}
            ids = {r["id"] for r in data[key]}
            if len(ids) != len(data[key]) or not ids or any(valid.get(r["id"]) != r for r in data[key]):
                raise ValueError(f"invalid {key} subset")
    options = {"epochs": 3, "batch_size": 4}
    if config.keys() - options.keys():
        raise ValueError("unknown balanced training parameter")
    options.update(config)
    if any(type(v) is not int or v < 1 for v in options.values()):
        raise ValueError("epochs and batch_size must be positive integers")
    validation = checksum(data["validation"])
    cache = state / ("fbank-v1-" + weights)
    cache.mkdir(parents=True, exist_ok=True)
    client, run_id = create_run(state, f"balanced-direct-ctc-{validation}", {"purpose": "validation"})
    folder = state / run_id
    artifacts = folder / "results"
    try:
        artifacts.mkdir(parents=True)
        options.update(seed=seed, lr=lr, optimizer="AdamW", device="cpu",
                       policy="core literal coverage; asr tie; clean background v1",
                       alphabet=BALANCED_ALPHABET, weights=weights, cache=cache.name,
                       validation=validation, positives=len(data["positive"]), negatives=len(data["negative"]),
                       dataset=checksum(data["positive"]) + "-" + checksum(data["negative"]))
        for key, value in options.items():
            client.log_param(run_id, key, value)
        for name, value in (("config", options), ("validation", data["validation"]),
                            ("duplicate_pcm_excluded", full["duplicate_pcm_excluded"])):
            (artifacts / f"{name}.json").write_text(json.dumps(value, ensure_ascii=False))
        selected = {r["id"]: r for r in data["validation"]}
        for epoch in range(options["epochs"]):
            plan = plan_epoch(data, seed=seed, epoch=epoch)
            (artifacts / f"epoch-{epoch}.json").write_text(json.dumps(plan, ensure_ascii=False))
            selected.update((r["id"], r) for r in plan["rows"])
        for key, row in selected.items():
            if not (cache / f"{key}.npy").exists():
                np.save(folder / key, read_pcm(root, row))
        subprocess.run([base / "gpuenv/bin/python", "-m", "approaches.direct_ctc.internal.series",
                        base, artifacts, cache], check=True,
                       env=dict(os.environ, CUDA_VISIBLE_DEVICES="", OMP_NUM_THREADS="1"))
        metrics = json.loads((artifacts / "metrics.json").read_text())
        metrics["total_seconds"] = perf_counter() - start
        for entry in json.loads((artifacts / "history.json").read_text()):
            for key, value in entry.items():
                client.log_metric(run_id, key, value, step=entry["epoch"])
        for key, value in metrics.items():
            if key == "total_seconds" or key.startswith("train_"):
                client.log_metric(run_id, key, value, step=metrics["epoch"])
        client.log_artifacts(run_id, str(artifacts))
        client.set_terminated(run_id)
        return dict(run_id=run_id, checkpoint=str(artifacts / "head.pt"), **metrics)
    except BaseException:
        client.set_terminated(run_id, status="FAILED")
        raise
