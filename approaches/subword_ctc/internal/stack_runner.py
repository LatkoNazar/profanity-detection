import hashlib
import json
import sys
from pathlib import Path

import torch
from torch import nn
from torch.utils.tensorboard import SummaryWriter

from approaches.direct_ctc.facade import feature_batch, stack_features
from shared.diagnostics.facade import observe
from .codec import load
from .diagnose import predict


def representation(outputs, control):
    model = nn.ModuleDict({name: nn.Identity() for name in
                           ["combined", *(f"stack{i}" for i in range(1, 7))]})
    frames = [outputs[r["id"]] for r in control]
    lengths = [len(x[-1]) for x in frames]
    with observe(model, dict.fromkeys(model, "BTC"), [0]) as session:
        session.start(0, lengths)
        for i, layer in enumerate(model.values(), -1):
            layer(nn.utils.rnn.pad_sequence([x[i] for x in frames], batch_first=True))
    return {r["layer"]: r for r in session.rows}


def batches(outputs, layer, rows, size, codec):
    for start in range(0, len(rows), size):
        subset = rows[start:start+size]
        yield subset, feature_batch([outputs[r["id"]][layer] for r in subset], subset, codec)


def train(head, batches, config, writer):
    optimizer = torch.optim.AdamW(head.parameters(), lr=config["lr"])
    count = len(batches)
    schedule = [0, count - 1, count * config["epochs"] - 1]
    losses = []
    with observe(head, {"1": "BTC"}, schedule) as session:
        for epoch in range(config["epochs"]):
            total = 0.
            for i, (rows, (x, lengths, labels, sizes)) in enumerate(batches):
                session.start(epoch * count + i, lengths)
                logits = head(x.cuda()).log_softmax(-1).transpose(0, 1)
                loss = nn.functional.ctc_loss(logits, labels.cuda(), lengths, sizes, reduction="sum") / len(rows)
                optimizer.zero_grad()
                loss.backward()
                session.before_step()
                optimizer.step()
                session.after_step()
                total += loss.item()
            losses.append(total / count)
            writer.add_scalar("loss", losses[-1], epoch)
    for row in session.rows:
        for metric in ("update_ratio", "gradient_norm", "output_gradient_norm"):
            writer.add_scalar(metric, row[metric], row["step"])
    return losses, session.rows


def run(root, cache, *folders):
    first = folders[0]
    rows = json.loads((first / "train.json").read_text())
    control = json.loads((first / "validation.json").read_text())
    weights = json.loads((first / "config.json").read_text())["weights"]
    outputs, error = stack_features(root, rows + control, weights, cache)
    diagnostics = representation(outputs, control)
    for i, folder in enumerate(folders):
        config = json.loads((folder / "config.json").read_text())
        codec = load(folder, config["tokenizer_sha256"])
        width = outputs[rows[0]["id"]][i].shape[1]
        torch.manual_seed(config["seed"])
        head = nn.Sequential(nn.LayerNorm(width, elementwise_affine=False), nn.Linear(width, len(codec))).cuda()
        training = list(batches(outputs, i, rows, config["batch_size"], codec))
        validation = batches(outputs, i, control, config["batch_size"], codec)
        with SummaryWriter(config["tensorboard"]) as writer:
            losses, trace = train(head, training, config, writer)
            report = predict(head.eval(), validation, codec, "probe", folder, writer)
            stats = diagnostics[config["layer"]]
            report.update(training=trace, losses=losses, **stats)
            report["metrics"].update(cka=stats["cka"], effective_rank=stats["effective_rank"],
                                     max_relative_error=error, loss=losses[-1])
            for key, value in report["metrics"].items():
                writer.add_scalar(key, value, len(losses))
        checkpoint = folder / "head.pt"
        torch.save(head.state_dict(), checkpoint)
        config.update(width=width, parameters=sum(p.numel() for p in head.parameters()),
                      checkpoint_sha256=hashlib.sha256(checkpoint.read_bytes()).hexdigest(),
                      torch=torch.__version__, gpu=torch.cuda.get_device_name())
        (folder / "config.json").write_text(json.dumps(config))
        (folder / "report.json").write_text(json.dumps(report, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
