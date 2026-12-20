import json
import sys
from copy import deepcopy
from pathlib import Path

import captum
import matplotlib.pyplot as plt
import torch
from captum.attr import IntegratedGradients
from torch.utils.tensorboard import SummaryWriter

from approaches.direct_ctc.facade import cached_batches
from approaches.temporal_ctc.facade import temporal_head
from shared.diagnostics.facade import evaluate, observe
from .codec import load, text

LAYERS = {"project": "BTC", "context.1": "BCT", "output": "BTC"}


def explain(head, features, logits, clip, folder, writer):
    target = clip["target_ids"][0]
    margins = logits[:, target] - logits[:, 0]
    frame = margins.argmax().item()

    def score(batch):
        values = head(batch)[:, frame]
        return values[:, target] - values[:, 0]

    attribution, delta = IntegratedGradients(score).attribute(
        features[None], baselines=features.mean(0).expand_as(features)[None],
        n_steps=64, internal_batch_size=8, return_convergence_delta=True)
    signed = attribution.sum(dim=-1)[0].detach().cpu()
    probabilities = logits.softmax(-1).cpu()
    name = clip["id"][:12]
    clip.update(frame=frame, target_id=target, margin=margins[frame].item(),
                objective="first target logit minus blank at maximum margin",
                ig_delta=delta.item(), ig_by_frame=signed.tolist(),
                blank=probabilities[:, 0].tolist(), target=probabilities[:, target].tolist(),
                heatmap=name + ".png")
    figure, axes = plt.subplots(2, 1, figsize=(11, 4), sharex=True, layout="constrained")
    figure.suptitle(f"{name}   ·   {clip['reference']}   ·   token {target} − blank at frame {frame}")
    heat = axes[0].imshow(probabilities[:, [0, target]].T, aspect="auto", vmin=0, vmax=1, interpolation="nearest")
    figure.colorbar(heat, ax=axes, label="CTC probability")
    axes[0].set_yticks([0, 1], ["blank", f"token {target}"])
    axes[1].bar(range(len(signed)), signed)
    axes[1].set(xlabel="Encoder frame", ylabel="Integrated gradients")
    for axis in axes:
        axis.axvline(frame, color="tomato", linestyle=":")
    figure.savefig(folder / clip["heatmap"])
    writer.add_figure("errors/" + name, figure)


def variants(head):
    yield "full", head
    for name in ("alpha_05", "alpha_0", "no_past", "no_bias"):
        model = deepcopy(head)
        conv = model.context[1]
        with torch.no_grad():
            if name == "no_past":
                conv.weight[:, :, :-1].zero_()
            elif name == "no_bias":
                conv.bias.zero_()
            else:
                alpha = .5 if name == "alpha_05" else 0.
                conv.weight.mul_(alpha)
                conv.bias.mul_(alpha)
        yield name, model
    yield "mask_half", head
    yield "delete_half", head


def predict(head, batches, codec, variant, folder, writer):
    clips = []
    explained = 0
    for rows, (inputs, lengths, _, _) in batches:
        features = inputs.cuda()
        if variant == "mask_half":
            features[:, 1::2] = 0
        elif variant == "delete_half":
            features = features[:, ::2]
            lengths = (lengths + 1) // 2
        with torch.no_grad():
            outputs = head(features)
        for row, values, n, x in zip(rows, outputs, lengths, features, strict=True):
            logits = values[:n]
            ids = [i for i in logits.argmax(-1).unique_consecutive().tolist() if i]
            words = codec.words(ids)
            clip = dict(id=row["id"], frames=int(n), target_ids=codec.encode(row["words"]),
                        predicted_ids=ids, prediction=words, reference=text(row["words"]))
            if variant == "full" and clip["reference"] and not words and explained < 2:
                explain(head, x[:n], logits, clip, folder, writer)
                explained += 1
            clips.append(clip)
    result = evaluate([r["target_ids"] for r in clips], [r["predicted_ids"] for r in clips],
                      [(r["reference"], text(r["prediction"])) for r in clips])
    for row, clip in zip(result["clips"], clips, strict=True):
        row.update(clip)
    return result


def smoke(head, batches, lr):
    optimizer = torch.optim.AdamW(head.parameters(), lr=lr)
    with observe(head.train(), LAYERS, schedule=[0, 1]) as obs:
        for step, (rows, (inputs, lengths, labels, sizes)) in enumerate(batches):
            obs.start(step, lengths)
            logits = head(inputs.cuda()).log_softmax(-1).transpose(0, 1)
            loss = torch.nn.functional.ctc_loss(logits, labels.cuda(), lengths, sizes, reduction="sum")
            optimizer.zero_grad()
            (loss / len(rows)).backward()
            obs.before_step()
            optimizer.step()
            obs.after_step()
    return obs.rows


def check_history(original, control, report):
    history = json.loads((original / "history.json").read_text())
    if history[4]["cer"] != report["metrics"]["cer"]:
        raise ValueError("historical CER mismatch")
    saved = json.loads((original / "validation-4.json").read_text())
    for ref, row, clip in zip(control, saved, report["clips"], strict=True):
        if (ref["id"], ref["words"], clip["prediction"]) != (row["id"], row["words"], row["prediction"]):
            raise ValueError("historical prediction mismatch")


def run(folder, cache):
    torch.set_num_threads(1)
    config = json.loads((folder / "config.json").read_text())
    torch.manual_seed(config["seed"])
    state = torch.load(folder / "head-4.pt", weights_only=True)
    codec = load(folder, state["tokenizer_sha256"])
    head = temporal_head(state["width"], codec)
    head.load_state_dict(state["head"])
    head.cuda().eval()
    control = json.loads((folder / "validation.json").read_text())
    training = json.loads((folder / "epoch-0.json").read_text())["rows"]

    def batches(rows):
        return cached_batches(cache, rows, batch_size=config["batch_size"], alphabet=codec)

    report = {}
    events = []
    with SummaryWriter(str(folder / "tensorboard")) as writer:
        validation = list(batches(control))
        for name, model in variants(head):
            report[name] = predict(model, validation, codec, name, folder, writer)
            if name == "full":
                check_history(folder, control, report[name])
            events.extend((name + "/" + k, v, 0) for k, v in report[name]["metrics"].items())
        report["training"] = smoke(head, batches(training), config["lr"])
        for row in report["training"]:
            events.extend((row["layer"] + "/" + k, v, row["step"])
                          for k, v in row.items() if k not in ("step", "layer"))
        for key, value, step in events:
            writer.add_scalar(key, value, step)
    runtime = dict(torch=str(torch.__version__), cuda=torch.version.cuda, gpu=torch.cuda.get_device_name(),
                   captum=captum.__version__, tokenizer_sha256=codec.sha256, vocab_size=len(codec),
                   ig_steps=64, ig_baseline="clip temporal mean", smoke_steps=2)
    for name, data in (("report", report), ("events", events), ("runtime", runtime)):
        (folder / f"{name}.json").write_text(json.dumps(data, allow_nan=False))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
