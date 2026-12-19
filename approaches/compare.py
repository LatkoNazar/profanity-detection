import argparse
import csv
import hashlib
import json
from collections import Counter
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from approaches.tinyasr_finetuned import facade as finetuned
from shared.audio.facade import read_clip
from shared.tracking.facade import create_run
from shared.training.facade import digest, read_manifest, select


DEFAULT_APPROACHES = ("cnn", "tinyasr")
APPROACHES = (*DEFAULT_APPROACHES, "tinyasr_finetuned")


def _metrics(counts):
    tn, fp, fn, tp = (counts[pair] for pair in ((0, 0), (0, 1), (1, 0), (1, 1)))
    return {
        "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "precision": tp / max(1, tp + fp),
        "recall": tp / max(1, tp + fn),
        "f1": 2 * tp / max(1, 2 * tp + fp + fn),
    }


def _predict(predictors, clips, state, cache):
    for name, predict in predictors.items():
        predictions = predict(clips.copy(), state=state, cache=cache)
        if len(predictions) != len(clips):
            raise ValueError(f"wrong prediction count for {name}")
        for row in predictions:
            if row["label"] not in (0, 1) or not row["model_id"]:
                raise ValueError(f"invalid prediction for {name}")
        yield name, predictions


def _evaluate(output, predictors, keys, val, paths, state, cache):
    models = {}
    counts = {name: Counter() for name in predictors}
    with output.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, ["approach", "id", "target", "label", "model_id", "score", "text"])
        writer.writeheader()
        for start in range(0, len(keys), 256):
            batch = keys[start:start + 256]
            clips = np.stack([read_clip(paths[key], key) for key in batch])
            for name, predictions in _predict(predictors, clips, state, cache):
                for key, row in zip(batch, predictions, strict=True):
                    if models.setdefault(name, row["model_id"]) != row["model_id"]:
                        raise ValueError(f"model changed for {name}")
                    target = val[key]["label"]
                    counts[name][target, row["label"]] += 1
                    writer.writerow(dict(row, approach=name, id=key, target=target))
    return models, {name: _metrics(matrix) for name, matrix in counts.items()}


def compare(predictors, manifest, *, state, cache, limit=0):
    if not predictors or limit < 0:
        raise ValueError("choose an approach and a nonnegative limit")
    train, val, paths = read_manifest(manifest)
    keys = select(val, {}, 42, limit)
    subset = {key: val[key] for key in keys}
    report = {
        "validation_hash": digest(val), "subset_hash": digest(subset),
        "manifest_hash": digest({"train": train, "val": val}),
        "val_count": len(val), "evaluated_count": len(keys),
        "positive_count": sum(row["label"] for row in subset.values()),
        "limit": limit, "seed": 42,
    }
    predictors = dict(predictors)
    for name, predict in predictors.items():
        if predict is finetuned.predict:
            report["manifest_sha256"] = hashlib.sha256(Path(manifest).read_bytes()).hexdigest()
            predictors[name] = finetuned.bind_export(cache, report["manifest_sha256"])
    pointer = state / "best.json"
    if pointer.exists() and json.loads(pointer.read_text())["validation_hash"] != report["validation_hash"]:
        raise ValueError("validation drift")
    tags = {k: report[k] for k in ("validation_hash", "subset_hash", "manifest_hash")}
    client, run = create_run(state, "speech-comparison", tags)
    try:
        for key, value in report.items():
            client.log_param(run, key, value)
        report["run_id"] = run
        with TemporaryDirectory() as folder:
            output = Path(folder) / "predictions.csv"
            models, metrics = _evaluate(output, predictors, keys, val, paths, state, cache)
            client.log_artifact(run, str(output))
        for name in predictors:
            client.log_param(run, f"{name}.model_id", models[name])
            for key, value in metrics[name].items():
                client.log_metric(run, f"{name}.{key}", value)
        client.set_terminated(run)
        return dict(report, models=models, metrics=metrics)
    except BaseException:
        client.set_terminated(run, "FAILED")
        raise


def main():
    parser = argparse.ArgumentParser()
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--audio", type=Path)
    source.add_argument("--manifest", type=Path, default=Path("data/experiment/balanced/manifest.csv"))
    parser.add_argument("--state", type=Path, default=Path("runs/balanced"))
    parser.add_argument("--cache", type=Path, default=Path("runs/tinyasr"))
    parser.add_argument("--limit", type=int, default=0, help="validation clips, 0 for all")
    parser.add_argument("--approaches", nargs="+", choices=APPROACHES, default=DEFAULT_APPROACHES)
    args = parser.parse_args()
    predictors = {name: import_module(f"approaches.{name}.facade").predict for name in args.approaches}
    if args.audio:
        clips = read_clip(args.audio)[None, :]
        report = {name: rows[0] for name, rows in _predict(predictors, clips, args.state, args.cache)}
    else:
        report = compare(predictors, args.manifest, state=args.state, cache=args.cache, limit=args.limit)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
