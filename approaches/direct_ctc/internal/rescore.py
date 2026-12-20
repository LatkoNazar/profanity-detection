import json
from hashlib import sha256
from time import perf_counter, time

from shared.tracking.facade import create_run
from ..facade import evaluate


def compare(root, folders):
    start = perf_counter()
    params = dict(epochs=5, clips=64, decoders="greedy,beam", separator="single space")

    def read(path, series):
        data = path.read_bytes()
        params[f"{series}_{path.stem}_sha256"] = sha256(data).hexdigest()
        return json.loads(data)

    control = read(root / "runs/direct007/validation.json", "007")
    if len(control) != 64 or len({r["id"] for r in control}) != 64:
        raise ValueError("007 control mismatch")
    report = []
    frames = None
    for series, folder in zip(("e04", "e05"), folders, strict=True):
        params[series] = str(folder.resolve())
        history = read(folder / "history.json", series)
        if [r["epoch"] for r in history] != list(range(5)):
            raise ValueError(f"{series} history mismatch")
        for epoch, previous in enumerate(history):
            path = folder / f"validation-{epoch}.json"
            rows = read(path, series)
            labels = [{k: v for k, v in r.items() if k not in ("prediction", "beam", "frames")}
                      for r in rows]
            lengths = [r["frames"] for r in rows]
            if labels != control or (frames is not None and lengths != frames):
                raise ValueError(f"{path} control mismatch")
            frames = lengths
            for decoder, field, prefix in (("greedy", "prediction", ""), ("beam", "beam", "beam_")):
                predictions = [dict(words=r["words"], prediction=r[field], quality=r["quality"])
                               for r in rows]
                metrics = evaluate(predictions)
                for key in ("f1", "agreed_f1", "weak_f1"):
                    if metrics[key] != previous[prefix + key]:
                        raise ValueError(f"{path} {prefix + key} mismatch")
                errors = [dict(id=r["id"], **p) for r, p in zip(rows, predictions)
                          if p["words"] != p["prediction"]]
                report.append(dict(series=series, epoch=epoch, decoder=decoder,
                                   metrics=metrics, errors=errors))
    return record(root / "runs/direct010", params, report, start)


def record(state, params, report, start):
    from mlflow.entities import Metric

    client, run = create_run(state, "direct-ctc", {"purpose": "e06"})
    try:
        folder = state / run / "results"
        folder.mkdir(parents=True)
        path = folder / "report.json"
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2))
        for key, value in params.items():
            client.log_param(run, key, value)
        for entry in report:
            prefix = f"{entry['series']}_{entry['decoder']}_"
            client.log_batch(run, metrics=[
                Metric(prefix + key, value, int(time()*1000), entry["epoch"])
                for key, value in entry["metrics"].items() if value is not None
            ])
        client.log_artifacts(run, str(folder))
        seconds = perf_counter() - start
        client.log_metric(run, "total_seconds", seconds)
        client.set_terminated(run)
        return dict(run_id=run, report=str(path), seconds=seconds)
    except BaseException:
        client.set_terminated(run, status="FAILED")
        raise
