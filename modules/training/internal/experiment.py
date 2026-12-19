import csv
import fcntl
import hashlib
import json
import random
import re
import subprocess
from importlib.metadata import version
from itertools import zip_longest
from pathlib import Path

import numpy as np
import torch

from .audio import fit, read_clip


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def read_manifest(path):
    train, val, paths, groups = {}, {}, {}, {}
    with path.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            key, group, split = row["id"], row["group"].strip(), row["split"]
            if not re.fullmatch("[0-9a-f]{64}", key) or not group or row["label"] not in ("0", "1") or split not in ("train", "val"):
                raise ValueError(f"invalid row for {key}")
            if key in paths:
                raise ValueError(f"duplicate ID {key}")
            if groups.setdefault(group, split) != split:
                raise ValueError(f"group leakage for {group}")
            paths[key] = path.parent / row["path"]
            target = train if split == "train" else val
            target[key] = {"label": int(row["label"]), "group": group}
    if {item["label"] for item in val.values()} != {0, 1}:
        raise ValueError("validation needs both classes")
    return train, val, paths


def select(rows, seen, seed, limit):
    pools = [[], []]
    for key in sorted(rows.keys() - seen.keys()):
        pools[rows[key]["label"]].append(key)
    rng = random.Random(seed)
    for pool in pools:
        rng.shuffle(pool)
    keys = [key for pair in zip_longest(*pools) for key in pair if key]
    return keys[:limit or None]


def snapshot_path(state, best):
    return state / "runs" / best["run_id"]


def prepare(manifest, state, best, limit, seed, fresh):
    rows, val, paths = read_manifest(manifest)
    seen = {}
    if best:
        folder = snapshot_path(state, best)
        snapshot = json.loads((folder / "snapshot.json").read_text())
        if digest(snapshot) != best["snapshot_hash"]:
            raise ValueError("snapshot hash mismatch")
        if val != snapshot["val"]:
            raise ValueError("validation drift")
        for key, row in snapshot["train"].items():
            if rows.get(key) != row:
                raise ValueError(f"missing or changed training row {key}")
        if not fresh:
            seen = snapshot["train"]
    new = select(rows, seen, seed, limit)
    snapshot = {"train": seen | {key: rows[key] for key in new}, "val": val}
    snapshot["new_ids"] = new
    snapshot["paths"] = {k: str(paths[k].resolve()) for k in snapshot["train"].keys() | val.keys()}
    needed = set(new) | val.keys()
    clips = {key: read_clip(paths[key], key) for key in sorted(needed)}

    def tensors(keys, labels):
        return (torch.from_numpy(np.stack([clips[k] for k in keys])),
                torch.tensor([labels[k]["label"] for k in keys], dtype=torch.float32))

    report = {
        "parent": best["run_id"] if best and not fresh else None,
        "new_ids": new,
        "train_count": len(snapshot["train"]),
        "val_count": len(val),
        "snapshot_hash": digest(snapshot),
        "validation_hash": digest(val),
        "manifest_hash": digest({"train": rows, "val": val}),
    }
    return report, snapshot, tensors(new, rows) if new else None, tensors(sorted(val), val)


def record(state, best, report, snapshot, training, validation, params):
    from mlflow import MlflowClient

    client = MlflowClient(tracking_uri=f"sqlite:///{state}/mlflow.db")
    name = "speech-pilot"
    experiment = client.get_experiment_by_name(name)
    experiment_id = (experiment.experiment_id if experiment else
                     client.create_experiment(name, artifact_location=(state / "artifacts").as_uri()))
    run = client.create_run(experiment_id).info.run_id
    report["run_id"] = run
    folder = snapshot_path(state, report)
    try:
        folder.mkdir(parents=True)
        for key, value in {**params, **report}.items():
            if key != "new_ids":
                client.log_param(run, key, str(value))
        client.log_param(run, "new_count", len(report["new_ids"]))
        revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=Path(__file__).parent,
                                  capture_output=True, text=True)
        client.set_tag(run, "mlflow.source.git.commit", revision.stdout.strip() or "unknown")
        client.set_tag(run, "manifest_hash", report["manifest_hash"])
        client.set_tag(run, "mlflow_version", version("mlflow"))
        client.set_tag(run, "evaluation", "weak-label clip pilot")
        checkpoint = None
        if report["parent"]:
            checkpoint = snapshot_path(state, best) / "model.pt"
            if hashlib.sha256(checkpoint.read_bytes()).hexdigest() != best["model_hash"]:
                raise ValueError("checkpoint hash mismatch")
        metrics = fit(training, validation, checkpoint, params["epochs"], params["seed"], folder,
                      lambda k, v, step: client.log_metric(run, k, v, step=step))
        for key, value in metrics.items():
            client.log_metric(run, key, value)
        report.update(metrics)
        report["model_hash"] = hashlib.sha256((folder / "model.pt").read_bytes()).hexdigest()
        report["promoted"] = not best or (metrics["val_f1"], -metrics["val_loss"]) > (
            best["val_f1"], -best["val_loss"])
        client.set_tag(run, "champion", "false")
        client.set_tag(run, "promoted", str(report["promoted"]).lower())
        (folder / "snapshot.json").write_text(json.dumps(snapshot, sort_keys=True))
        (folder / "report.json").write_text(json.dumps(report, indent=2))
        client.log_artifacts(run, str(folder))
        client.set_terminated(run)
    except Exception:
        client.set_terminated(run, "FAILED")
        raise
    if report["promoted"]:
        pending = state / "best.tmp"
        pending.write_text(json.dumps(report, indent=2))
        pending.replace(state / "best.json")
        client.set_tag(run, "champion", "true")
        if best:
            client.set_tag(best["run_id"], "champion", "false")
    return report


def execute(manifest, state, limit, epochs, seed, fresh, dry_run):
    if limit < 0 or epochs < 1:
        raise ValueError("limit must be nonnegative and epochs positive")
    state = Path(state).resolve()
    state.mkdir(parents=True, exist_ok=True)
    with (state / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        pointer = state / "best.json"
        best = json.loads(pointer.read_text()) if pointer.exists() else None
        prepared = prepare(Path(manifest), state, best, limit, seed, fresh)
        report = prepared[0]
        if dry_run or not report["new_ids"]:
            return dict(report, status="dry-run" if dry_run else "no-delta")
        params = dict(limit=limit, epochs=epochs, seed=seed, fresh=fresh,
                      model="logmel-cnn-v1", torch=torch.__version__, lr=0.002, batch_size=16)
        return record(state, best, *prepared, params)
