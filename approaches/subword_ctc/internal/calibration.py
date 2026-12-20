import json
import sys
from itertools import groupby
from pathlib import Path

import torch
from torch.utils.tensorboard import SummaryWriter

from approaches.direct_ctc.facade import cached_batches
from shared.diagnostics.facade import evaluate
from .codec import load, text
from .diagnose import check_history
from .gate_run import digest, select_dev
from .gated import restore


def write(path, data):
    path.write_text(json.dumps(data, allow_nan=False, ensure_ascii=False))


def variant(folder, series, scale, shift):
    state = torch.load(folder / f"{series}.pt", weights_only=True)
    for key in ("context.1.weight", "context.1.bias"):
        state["head"][key].mul_(scale)
    return dict(state, scale=scale, blank_shift=shift)


def settings(config):
    for series in ("e11", "e14"):
        for scale in config["scales"]:
            for shift in config["shifts"]:
                name = series if (scale, shift) == (1, 0) else f"{series}_{scale}_{shift}"
                yield name, (series, scale, shift)


@torch.no_grad()
def predict(folder, rows, cache, codec, grid, size):
    models = {}
    for series, scale, shift in grid.values():
        if (series, scale) not in models:
            models[series, scale] = restore(variant(folder, series, scale, 0), codec).cuda()
    ids = {name: [] for name in grid}
    for _, (inputs, lengths, _, _) in cached_batches(cache, rows, batch_size=size, alphabet=codec):
        inputs = inputs.cuda()
        for key, head in models.items():
            logits = head(inputs)
            values, tokens = logits[..., 1:].max(-1)
            names = [name for name, params in grid.items() if params[:2] == key]
            shifts = logits.new_tensor([grid[name][2] for name in names])[:, None, None]
            paths = torch.where(logits[..., 0] + shifts >= values, 0, tokens + 1).cpu().numpy()
            for name, batch in zip(names, paths, strict=True):
                ids[name].extend([i for i, _ in groupby(path[:n].tolist()) if i]
                                 for path, n in zip(batch, lengths.tolist(), strict=True))
    return ids


def score(rows, codec, predicted):
    targets = [codec.encode(row["words"]) for row in rows]
    words = [codec.words(ids) for ids in predicted]
    pairs = [(text(r["words"]), text(w)) for r, w in zip(rows, words, strict=True)]
    report = evaluate(targets, predicted, pairs)
    for clip, row, target, ids, prediction in zip(report["clips"], rows, targets, predicted, words, strict=True):
        clip.update(id=row["id"], words=row["words"], target_ids=target, predicted_ids=ids, prediction=prediction)
    return report


def run(folder, cache):
    config = json.loads((folder / "config.json").read_text())
    codec = load(folder, config["tokenizer_sha256"])
    grid = dict(settings(config))
    dev = json.loads((folder / "dev.json").read_text())
    features = Path(config["dev"]) / "features"
    predictions = predict(folder, dev, features, codec, grid, 32)
    metrics = {name: score(dev, codec, ids)["metrics"] for name, ids in predictions.items()}
    selected = select_dev(metrics["e11"], metrics)
    write(folder / "dev_predictions.json", predictions)
    decision = folder / "decision.json"
    write(decision, dict(selected=selected, grid=grid, metrics=metrics, dev_sha256=config["dev_sha256"]))
    checkpoint = folder / "selected.pt"
    torch.save(variant(folder, *grid[selected]), checkpoint)
    saved = torch.load(checkpoint, weights_only=True)
    head = restore(saved, codec).cuda()
    control = json.loads((folder / "validation.json").read_text())
    fixed = {name: grid[name] for name in ("e11", "e14", selected)}
    results = predict(folder, control, cache, codec, fixed, config["batch_size"])
    with torch.inference_mode():
        restored = []
        for _, (inputs, lengths, _, _) in cached_batches(cache, control, batch_size=config["batch_size"], alphabet=codec):
            logits = head(inputs.cuda())
            logits[..., 0] += saved["blank_shift"]
            restored.extend([i for i, _ in groupby(path[:n]) if i]
                            for path, n in zip(logits.argmax(-1).tolist(), lengths.tolist(), strict=True))
        if restored != results[selected]:
            raise ValueError("selected checkpoint predictions changed")
    report = {name: score(control, codec, ids) for name, ids in results.items()}
    check_history(folder, control, report["e11"])
    write(folder / "report.json", report)
    events = []
    with SummaryWriter(str(folder / "tensorboard")) as writer:
        for split, scores in (("dev", metrics), ("007", {k: v["metrics"] for k, v in report.items()})):
            for name, data in scores.items():
                for key, value in data.items():
                    tag = f"{split}/{name}/{key}"
                    writer.add_scalar(tag, value, 0)
                    events.append((tag, value, 0))
    write(folder / "events.json", events)
    write(folder / "runtime.json", dict(torch=str(torch.__version__), cuda=torch.version.cuda,
                                        gpu=torch.cuda.get_device_name(), selected=selected,
                                        decision_sha256=digest(decision), dev_batch_size=32))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
