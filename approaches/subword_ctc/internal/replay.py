import hashlib
import json
import subprocess
from time import time

from shared.ctc.facade import prepare_probe
from shared.tracking.facade import create_run

SOURCES = {
    "e11": ("9f46bd1bb1704b56838c1ffe01b198a5", "5f3a802f36291904aea8f7ba1123765535e7f637eea21af2e3bbd1a7ef4500c3"),
    "e12": ("a90b63db8727449ea40e12ea508c3b94", "bd9d4802530b01688bd903786d0568bc89f09b80e4bebe652b2878b54b42d627"),
    "e13": ("5e1b822c81e94063ae7b401f19656785", "ad77ec48260236dbd5ea04dd17071c03558e30b2470b7e436006912f31cc8021"),
}


def replay(root, state, series):
    from mlflow.entities import Metric

    source, expected = SOURCES[series]
    original = root / "runs/direct015" / source / "results"
    client, run = create_run(state, "ctc-diagnostics", {"purpose": series})
    folder = state / run / "results"
    try:
        folder.mkdir(parents=True)
        cache, config = prepare_probe(root, folder, series)
        if (original / "validation.json").read_bytes() != (folder / "validation.json").read_bytes():
            raise ValueError("historical validation mismatch")
        for name in ("history", "validation-4"):
            data = (original / f"{name}.json").read_bytes()
            config[f"source_{name}_sha256"] = hashlib.sha256(data).hexdigest()
            (folder / f"{name}.json").write_bytes(data)
        checkpoint = (original / "head-4.pt").read_bytes()
        if hashlib.sha256(checkpoint).hexdigest() != expected:
            raise ValueError("checkpoint hash mismatch")
        (folder / "head-4.pt").write_bytes(checkpoint)
        (folder / "tokenizer.model").write_bytes((original / "tokenizer.model").read_bytes())
        config.update(run_id=run, git_sha=client.get_run(run).data.tags["mlflow.source.git.commit"],
                      artifacts=str(folder), checkpoint_sha256=expected, source_run=source,
                      tensorboard=str(folder / "tensorboard"), replay_epoch=5)
        subprocess.run([root / "checkpoints/gpuenv/bin/python", "-m",
                        "approaches.subword_ctc.internal.diagnose", folder, cache], check=True)
        config.update(json.loads((folder / "runtime.json").read_text()))
        (folder / "config.json").write_text(json.dumps(config))
        for key, value in config.items():
            client.log_param(run, key, value)
        events = json.loads((folder / "events.json").read_text())
        for i in range(0, len(events), 500):
            client.log_batch(run, metrics=[Metric(k, v, int(time()*1000), step)
                                           for k, v, step in events[i:i+500]])
        client.log_artifacts(run, str(folder))
        client.set_terminated(run)
        return dict(run_id=run, artifacts=str(folder), predictions=str(folder / "report.json"),
                    metrics=json.loads((folder / "report.json").read_text())["full"]["metrics"])
    except BaseException:
        client.set_terminated(run, status="FAILED")
        raise
