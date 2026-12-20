import hashlib
import json
import subprocess
from time import time

from shared.ctc.facade import prepare_comparison
from shared.tracking.facade import create_run
from .replay import SOURCES


def select_dev(base, candidates):
    eligible = {key: m for key, m in candidates.items()
                if m["empty_positive"] < base["empty_positive"] and m["fp"] <= base["fp"]
                and m["cer"] <= base["cer"] and m["token_f1"] >= base["token_f1"]}
    return min(eligible, key=lambda k: (eligible[k]["empty_positive"], eligible[k]["fp"],
                                        eligible[k]["cer"], -eligible[k]["token_f1"], k), default="e11")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def experiment(root, state, probe):
    from mlflow.entities import Metric

    client, run = create_run(state, "ctc-gate", {"purpose": "probe-e14" if probe else "e14"})
    folder = state / run / "results"
    try:
        folder.mkdir(parents=True)
        cache, config = prepare_comparison(root, folder, "e14", probe=probe)
        source, expected = SOURCES["e11"]
        original = root / "runs/direct015" / source / "results"
        for name in ["validation"] + [f"epoch-{i}" for i in range(5)]:
            if digest(original / f"{name}.json") != config[f"e04_{name}_sha256"]:
                raise ValueError("E11 input mismatch")
        if digest(original / "head-4.pt") != expected:
            raise ValueError("E11 checkpoint mismatch")
        (folder / "tokenizer.model").write_bytes((original / "tokenizer.model").read_bytes())
        if digest(folder / "tokenizer.model") != "6f18d79ae44002424bf4941eeb6d93134e580a12e95192937c3923f43a568f64":
            raise ValueError("E11 tokenizer mismatch")
        config.update(run_id=run, git_sha=client.get_run(run).data.tags["mlflow.source.git.commit"],
                      artifacts=str(folder), source_run=source, e11_sha256=expected,
                      tokenizer_sha256=digest(folder / "tokenizer.model"), vocab_size=128,
                      tensorboard=str(folder / "tensorboard"), gate_init=.5, gate_channels=256)
        (folder / "config.json").write_text(json.dumps(config))
        subprocess.run([root / "checkpoints/gpuenv/bin/python", "-m",
                        "approaches.subword_ctc.internal.gated", folder, cache], check=True)
        config.update(json.loads((folder / "runtime.json").read_text()))
        config.update({p.stem + "_sha256": digest(p) for p in folder.glob("*.pt")})
        (folder / "config.json").write_text(json.dumps(config))
        for key, value in config.items():
            client.log_param(run, key, value)
        events = json.loads((folder / "events.json").read_text())
        for i in range(0, len(events), 500):
            client.log_batch(run, metrics=[Metric(k, v, int(time()*1000), step)
                                           for k, v, step in events[i:i+500]])
        client.log_artifacts(run, str(folder))
        client.set_terminated(run)
        return dict(run_id=run, artifacts=str(folder))
    except BaseException:
        client.set_terminated(run, status="FAILED")
        raise
