import json
import sys
from pathlib import Path
from time import perf_counter

import numpy as np
import torch
from torch.nn.functional import ctc_loss

from .model import batch, checksum, classifier, decode, digest, encoder, feature_key, features
from .scoring import evaluate
from .beam import decode_beam, trie


def path(folder, row):
    return folder / (feature_key(row) + ".npy")


def extract(base, folder, cache, rows, weights, device, write_hashes):
    pending = [row for row in rows if path(folder.parent, row).is_file()]
    if not pending:
        return
    model = encoder(base, weights).to(device)
    for row in pending:
        audio = np.load(path(folder.parent, row))
        values = features(model, audio)
        temporary = path(folder.parent, row)
        np.save(temporary, values.cpu().numpy())
        target = path(cache, row)
        temporary.replace(target)
        if write_hashes:
            stamp = temporary.with_suffix(".sha256")
            stamp.write_text(digest(target))
            stamp.replace(target.with_suffix(".sha256"))


def batches(cache, rows, size, alphabet):
    for offset in range(0, len(rows), size):
        subset = rows[offset:offset+size]
        values = [torch.from_numpy(np.load(path(cache, r))) for r in subset]
        yield subset, batch(values, subset, alphabet)


@torch.no_grad()
def predict(head, cache, rows, size, alphabet, lexicon=None):
    predictions = []
    for subset, (inputs, lengths, _, _) in batches(cache, rows, size, alphabet):
        for logits, n, row in zip(head(inputs.to(next(head.parameters()).device)).cpu(), lengths, subset):
            predictions.append(dict(row, frames=int(n), prediction=decode(logits[:n], alphabet)))
            if lexicon is not None:
                predictions[-1]["beam"] = decode_beam(logits[:n], alphabet, lexicon)
    return predictions


def run(base, folder, cache, factory=classifier, codec=None):
    start = perf_counter()
    config = json.loads((folder / "config.json").read_text())
    validation = json.loads((folder / "validation.json").read_text())
    torch.set_num_threads(1)
    plans = []
    for i in range(config["epochs"]):
        plan = json.loads((folder / f"epoch-{i}.json").read_text())
        if checksum(plan["rows"]) != plan["sha256"]:
            raise ValueError(f"changed plan for epoch {i}")
        plans.append(plan["rows"])
    selected = {path(cache, r): r for rows in [validation, *plans] for r in rows}
    device = torch.device(config["device"])
    if device.type == "cuda":
        if not torch.cuda.is_available():
            raise RuntimeError("CUDA requested but unavailable")
        runtime = dict(gpu=torch.cuda.get_device_name(), torch=str(torch.__version__), cuda=torch.version.cuda)
        (folder / "runtime.json").write_text(json.dumps(runtime))
        print(json.dumps(runtime), flush=True)
    comparison = "cache_sha256" in config
    if not comparison:
        extract(base, folder, cache, selected.values(), config["weights"], device, config.get("recipe") == "e05")
    alphabet = codec or config["alphabet"]
    encoding = dict(tokenizer_sha256=codec.sha256) if codec else dict(alphabet=alphabet)
    baseline = "recipe" in config
    vocab = {w for row in plans[0] for w in row["words"]}
    if comparison:
        vocab = set(json.loads((folder / "vocabulary.json").read_text()))
    lexicon = trie(vocab, alphabet) if baseline else None
    width = np.load(path(cache, validation[0])).shape[-1]
    if baseline:
        (folder / "vocabulary.json").write_text(json.dumps(sorted(vocab), ensure_ascii=False))
        for row in selected.values():
            values = np.load(path(cache, row))
            if (values.ndim != 2 or not len(values) or values.shape[1] != width
                    or values.dtype != np.float32 or not np.isfinite(values).all()):
                raise ValueError(f"invalid features for {row['id']}")
            batch([torch.from_numpy(values)], [row], alphabet)
    torch.manual_seed(config["seed"])
    head = factory(width, alphabet).to(device)
    if config.get("recipe") == "e05":
        import hashlib

        initial = {k: hashlib.sha256(v.cpu().numpy()).hexdigest() for k, v in head.state_dict().items()}
        (folder / "initial.json").write_text(json.dumps(initial))
    optimizer = torch.optim.AdamW(head.parameters(), lr=config["lr"])
    history = []
    size = config["batch_size"]
    for epoch, rows in enumerate(plans):
        total = 0
        for subset, (inputs, lengths, labels, sizes) in batches(cache, rows, size, alphabet):
            logits = head(inputs.to(device)).log_softmax(-1).transpose(0, 1)
            loss = ctc_loss(logits, labels.to(device), lengths, sizes, reduction="sum")
            if not torch.isfinite(loss):
                raise ValueError(f"nonfinite CTC loss at epoch {epoch}")
            total += loss.item()
            optimizer.zero_grad()
            (loss / len(subset)).backward()
            optimizer.step()
        checkpoint = folder / (f"head-{epoch}.pt" if baseline else "head.pt")
        torch.save(dict(head={k: v.cpu() for k, v in head.state_dict().items()}, base=str(base), weights=config["weights"],
                        width=width, **encoding), checkpoint)
        restored = factory(width, alphabet).to(device)
        restored.load_state_dict(torch.load(checkpoint, weights_only=True)["head"])
        predictions = predict(restored.eval(), cache, validation, size, alphabet, lexicon)
        report = dict(epoch=epoch, loss=total/len(rows), seconds=perf_counter()-start,
                      **evaluate(predictions))
        if baseline:
            beam = [dict(r, prediction=r["beam"]) for r in predictions]
            (folder / f"beam-{epoch}.json").write_text(json.dumps(beam, ensure_ascii=False))
            for prefix, results in (("", predictions), ("beam_", beam)):
                repeated = [r for r in results if len(set(r["words"])) < len(r["words"])]
                scores = evaluate(results)
                scores.update(repeated=len(repeated),
                              repeated_exact=sum(r["words"] == r["prediction"] for r in repeated),
                              positives_exact=sum(bool(r["words"]) and r["words"] == r["prediction"]
                                                  for r in results),
                              oov=sum(w not in vocab for r in results for w in r["words"]))
                report.update({prefix + k: v for k, v in scores.items()})
        if device.type == "cuda":
            report["cuda_peak_bytes"] = torch.cuda.max_memory_allocated()
        history.append(report)
        print(json.dumps(report), flush=True)
        (folder / f"validation-{epoch}.json").write_text(json.dumps(predictions, ensure_ascii=False))
    if comparison:
        from shared.ctc.facade import benchmark

        stats = benchmark(restored, np.load(path(cache, validation[0])))
        (folder / "benchmark.json").write_text(json.dumps(stats))
        restored.to(device)
    training = predict(restored, cache, rows, size, alphabet)
    report = {**report, **{"train_" + k: v for k, v in evaluate(training).items()}}
    for name, value in (("history", history), ("metrics", report), ("predictions", predictions),
                        ("training_predictions", training)):
        (folder / f"{name}.json").write_text(json.dumps(value, ensure_ascii=False))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
