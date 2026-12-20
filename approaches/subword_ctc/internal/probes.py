import hashlib
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from shared.ctc.facade import prepare_probe
from shared.tracking.facade import create_run
from .replay import SOURCES

SOURCE = SOURCES["e11"][0]
TOKENIZER = "6f18d79ae44002424bf4941eeb6d93134e580a12e95192937c3923f43a568f64"
PLAN = "4e5edda003c2664b0c53449aeec20c943461e76b5d8c58c26fd5f78d6e37061c"
CONTROL = "c1d8b0f5711994656b3e1771dd787c90acca431bd45bd2b5b7c67f60b30630db"


def checked(path, expected):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"changed input {path}")
    return data


def subset(root, per_class):
    original = root / "runs/direct015" / SOURCE / "results"
    rows = json.loads(checked(original / "epoch-0.json", PLAN))["rows"]
    control = json.loads(checked(root / "runs/direct007/validation.json", CONTROL))
    checked(original / "validation.json", CONTROL)
    remaining = [per_class, per_class]
    selected = []
    for row in rows:
        label = bool(row["words"])
        if remaining[label]:
            selected.append(row)
            remaining[label] -= 1
    if any(remaining) or len({r["id"] for r in selected}) != len(selected):
        raise ValueError("incomplete or repeated probe subset")
    if {r.get("pcm_sha256", r["id"]) for r in selected} & {r["id"] for r in control}:
        raise ValueError("control PCM overlap")
    for key in ("id", "group"):
        if {r[key] for r in selected} & {r[key] for r in control}:
            raise ValueError("control overlap")
    return selected


def compare(root, state, smoke):
    original = root / "runs/direct015" / SOURCE / "results"
    rows = subset(root, 4 if smoke else 512)
    plan = json.dumps(rows, ensure_ascii=False).encode()
    tokenizer = checked(original / "tokenizer.model", TOKENIZER)
    runs = {}
    results = []
    with TemporaryDirectory() as directory:
        folder = Path(directory)
        cache, base = prepare_probe(root, folder, "e11")
        index = checked(root / "runs/direct008/cache.sha256", base["cache_sha256"])
        checks = {root / path: digest for digest, path in (s.split() for s in index.decode().splitlines())}
        for row in rows:
            path = cache / (row.get("pcm_sha256", row["id"]) + ".npy")
            checked(path, checks[path])
        try:
            for layer in [f"stack{i}" for i in range(1, 7)] + ["combined"]:
                client, run = create_run(state, "ctc-stacks", {"purpose": layer})
                out = state / run / "results"
                runs[run] = out
                out.mkdir(parents=True)
                config = dict(run_id=run, source_run=SOURCE, layer=layer, device="cuda",
                              git_sha=client.get_run(run).data.tags["mlflow.source.git.commit"],
                              tokenizer_sha256=TOKENIZER, weights=base["weights"], cache_sha256=base["cache_sha256"],
                              subset_sha256=hashlib.sha256(plan).hexdigest(), validation_sha256=CONTROL,
                              epoch_sha256=PLAN, seed=42, epochs=1 if smoke else 10, batch_size=4,
                              training_clips=len(rows), policy="local research only", optimizer="AdamW", lr=.001,
                              artifacts=str(out), tensorboard=str(out / "tensorboard"))
                (out / "config.json").write_text(json.dumps(config))
                (out / "train.json").write_bytes(plan)
                (out / "tokenizer.model").write_bytes(tokenizer)
                (out / "validation.json").write_bytes((folder / "validation.json").read_bytes())
            subprocess.run([root / "checkpoints/gpuenv/bin/python", "-m",
                            "approaches.subword_ctc.internal.stack_runner", root, cache, *runs.values()], check=True)
            for run, out in list(runs.items()):
                config = json.loads((out / "config.json").read_text())
                report = json.loads((out / "report.json").read_text())
                for key, value in config.items():
                    client.log_param(run, key, value)
                for key, value in report["metrics"].items():
                    client.log_metric(run, key, value)
                client.log_artifacts(run, str(out))
                client.set_terminated(run)
                del runs[run]
                results.append(dict(**config, predictions=str(out / "report.json"), metrics=report["metrics"]))
        finally:
            for run in runs:
                client.set_terminated(run, status="FAILED")
    return results
