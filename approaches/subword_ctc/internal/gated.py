import json
import sys
from pathlib import Path

import torch
from torch import nn

from approaches.direct_ctc.facade import cached_batches
from approaches.temporal_ctc.facade import temporal_head
from shared.diagnostics.facade import observe
from .codec import load


class ChannelGate(nn.Module):
    def __init__(self, channels):
        super().__init__()
        self.logits = nn.Parameter(torch.zeros(channels, 1))

    def forward(self, context):
        return self.logits.sigmoid() * context


def model(width, codec, gated):
    head = temporal_head(width, codec)
    if gated:
        head.context.append(ChannelGate(head.context[1].out_channels))
    return head


def restore(state, codec):
    head = model(state["width"], codec, state.get("gated", False))
    head.load_state_dict(state["head"])
    return head.eval()


def train(folder, cache):
    from torch.utils.tensorboard import SummaryWriter

    config = json.loads((folder / "config.json").read_text())
    codec = load(folder, config["tokenizer_sha256"])
    torch.manual_seed(config["seed"])
    head = model(512, codec, True).cuda()
    optimizer = torch.optim.AdamW(head.parameters(), lr=config["lr"])
    layers = {"project": "BTC", "context.1": "BCT", "context.2": "BCT", "output": "BTC"}
    steps = config["training_clips_per_epoch"] // config["batch_size"]
    schedule = [i * steps + j for i in range(config["epochs"]) for j in (0, steps - 1)]
    events = []
    with observe(head, layers, schedule) as obs:
        for epoch in range(config["epochs"]):
            rows = json.loads((folder / f"epoch-{epoch}.json").read_text())["rows"]
            total = 0
            batches = cached_batches(cache, rows, batch_size=config["batch_size"], alphabet=codec)
            for i, (subset, (inputs, lengths, labels, sizes)) in enumerate(batches):
                obs.start(epoch * steps + i, lengths)
                logits = head(inputs.cuda()).log_softmax(-1).transpose(0, 1)
                loss = nn.functional.ctc_loss(logits, labels.cuda(), lengths, sizes, reduction="sum")
                if not torch.isfinite(loss):
                    raise ValueError("nonfinite CTC loss")
                total += loss.item()
                optimizer.zero_grad()
                (loss / len(subset)).backward()
                obs.before_step()
                optimizer.step()
                obs.after_step()
            path = folder / f"head-{epoch}.pt"
            torch.save(dict(width=512, head={k: v.cpu() for k, v in head.state_dict().items()},
                            gated=True, tokenizer_sha256=codec.sha256, weights=config["weights"]), path)
            restored = restore(torch.load(path, weights_only=True), codec).cuda()
            with torch.no_grad():
                sample = inputs.cuda()
                torch.testing.assert_close(head(sample), restored(sample), rtol=0, atol=0)
                gate = head.context[2].logits.sigmoid()
                events.extend((key, value, epoch) for key, value in
                              dict(loss=total / len(rows), gate_mean=gate.mean().item(),
                                   gate_min=gate.min().item(), gate_max=gate.max().item()).items())
    for row in obs.rows:
        events.extend((row["layer"] + "/" + k, v, row["step"])
                      for k, v in row.items() if k not in ("step", "layer"))
    with SummaryWriter(str(folder / "tensorboard")) as writer:
        for key, value, step in events:
            writer.add_scalar(key, value, step)
    runtime = dict(torch=str(torch.__version__), cuda=torch.version.cuda, gpu=torch.cuda.get_device_name())
    for name, data in (("training", obs.rows), ("events", events), ("runtime", runtime)):
        (folder / f"{name}.json").write_text(json.dumps(data, allow_nan=False))


if __name__ == "__main__":
    train(*map(Path, sys.argv[1:]))
