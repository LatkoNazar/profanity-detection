import json
import sys
from pathlib import Path
from time import perf_counter

import numpy as np
import torch
from torch.nn.functional import ctc_loss

from .model import BALANCED_ALPHABET, batch, classifier, decode, encoder, features
from .scoring import evaluate


def path(folder, row):
    return folder / (row["id"] + ".npy")


def extract(base, folder, cache, rows, weights):
    missing = [row for row in rows if not path(cache, row).exists()]
    if not missing:
        return
    model = encoder(base, weights)
    for row in missing:
        audio = np.load(path(folder.parent, row))
        values = features(model, audio)
        temporary = path(folder.parent, row)
        np.save(temporary, values.numpy())
        temporary.replace(path(cache, row))


def batches(cache, rows, size):
    for offset in range(0, len(rows), size):
        subset = rows[offset:offset+size]
        values = [torch.from_numpy(np.load(path(cache, r))) for r in subset]
        yield subset, batch(values, subset, BALANCED_ALPHABET)


@torch.no_grad()
def predict(head, cache, rows, size):
    predictions = []
    for subset, (inputs, lengths, _, _) in batches(cache, rows, size):
        for logits, n, row in zip(head(inputs), lengths, subset):
            predictions.append(dict(row, frames=int(n), prediction=decode(logits[:n], BALANCED_ALPHABET)))
    return predictions


def run(base, folder, cache):
    start = perf_counter()
    config = json.loads((folder / "config.json").read_text())
    validation = json.loads((folder / "validation.json").read_text())
    torch.set_num_threads(1)
    plans = [json.loads((folder / f"epoch-{i}.json").read_text())["rows"]
             for i in range(config["epochs"])]
    selected = {r["id"]: r for rows in [validation, *plans] for r in rows}
    extract(base, folder, cache, selected.values(), config["weights"])
    width = np.load(path(cache, validation[0])).shape[-1]
    torch.manual_seed(config["seed"])
    head = classifier(width, BALANCED_ALPHABET)
    optimizer = torch.optim.AdamW(head.parameters(), lr=config["lr"])
    history = []
    size = config["batch_size"]
    for epoch, rows in enumerate(plans):
        total = 0
        for subset, (inputs, lengths, labels, sizes) in batches(cache, rows, size):
            logits = head(inputs).log_softmax(-1).transpose(0, 1)
            loss = ctc_loss(logits, labels, lengths, sizes, reduction="sum")
            if not torch.isfinite(loss):
                raise ValueError(f"nonfinite CTC loss at epoch {epoch}")
            total += loss.item()
            optimizer.zero_grad()
            (loss / len(subset)).backward()
            optimizer.step()
        checkpoint = folder / "head.pt"
        torch.save(dict(head=head.state_dict(), base=str(base), weights=config["weights"],
                        alphabet=BALANCED_ALPHABET, width=width), checkpoint)
        restored = classifier(width, BALANCED_ALPHABET)
        restored.load_state_dict(torch.load(checkpoint, weights_only=True)["head"])
        predictions = predict(restored.eval(), cache, validation, size)
        report = dict(epoch=epoch, loss=total/len(rows), seconds=perf_counter()-start,
                      **evaluate(predictions))
        history.append(report)
        print(json.dumps(report), flush=True)
        (folder / f"validation-{epoch}.json").write_text(json.dumps(predictions, ensure_ascii=False))
    training = predict(restored, cache, rows, size)
    report = {**report, **{"train_" + k: v for k, v in evaluate(training).items()}}
    for name, value in (("history", history), ("metrics", report), ("predictions", predictions),
                        ("training_predictions", training)):
        (folder / f"{name}.json").write_text(json.dumps(value, ensure_ascii=False))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
