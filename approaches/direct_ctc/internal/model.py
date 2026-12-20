import hashlib
import json
import sys
from functools import lru_cache
from pathlib import Path
from time import perf_counter

import numpy as np
import torch
from torch import nn

ALPHABET = "_ абвгґдеёжзийіїєклмнопрстуфхцчшщъыьэюя'-"
BALANCED_ALPHABET = ALPHABET + "cfku"
V2_ALPHABET = BALANCED_ALPHABET + "gin"


def feature_key(row):
    return row.get("feature_key", row.get("pcm_sha256", row["id"]))


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def encoder(base, expected):
    recipe = base / "tinyasr/train"
    weights = base / "tinyasr/checkpoints/float32/en-ru-uk/model.safetensors"
    if digest(weights) != expected:
        raise ValueError("TinyASR weights changed")
    sys.path[:0] = list(map(str, [recipe / "zipformer_v9a", recipe, recipe / "support",
                             recipe / "support/tdt", base / "icefall"]))
    import train
    from checkpoint import load

    params = train.get_params()
    params.update(vars(train.get_parser().parse_args([])))
    params.update(use_ctc=True, use_transducer=False, tdt_durations="", causal=True,
                  num_encoder_layers="2,2,3,3,3,2", chunk_size="16", left_context_frames="128",
                  vocab_size=len(ALPHABET), blank_id=0)
    model = train.get_model(params)
    state = load(weights)
    for name in ("encoder_embed", "encoder"):
        prefix = name + "."
        getattr(model, name).load_state_dict({k[len(prefix):]: v for k, v in state.items()
                                              if k.startswith(prefix)}, strict=True)
    return model.requires_grad_(False).eval()


@torch.no_grad()
def features(model, audio):
    from lhotse import Fbank

    if audio.dtype != np.float32 or audio.ndim != 1 or len(audio) < 3200 or not np.isfinite(audio).all():
        raise ValueError("expected at least 200 ms of finite mono float32 PCM at 16 kHz")
    frames = torch.from_numpy(Fbank().extract(audio, 16000))
    device = next(model.encoder.parameters()).device
    values, lengths = model.forward_encoder(frames[None].to(device), torch.tensor([len(frames)], device=device))
    return values[0, :lengths.item()]


def classifier(width, alphabet=ALPHABET):
    return nn.Sequential(nn.LayerNorm(width), nn.Linear(width, 256), nn.GELU(),
                         nn.Linear(256, len(alphabet)))


def decode(logits, alphabet=ALPHABET):
    ids = logits.argmax(-1)
    if not isinstance(alphabet, str):
        return alphabet.decode(ids.tolist())
    ids = ids.unique_consecutive().tolist()
    return "".join(alphabet[i] for i in ids if i).split()


@lru_cache(maxsize=1)
def restore(checkpoint, mtime, factory):
    state = torch.load(checkpoint, map_location="cpu", weights_only=True)
    if state["alphabet"] not in (ALPHABET, BALANCED_ALPHABET, V2_ALPHABET):
        raise ValueError("unexpected CTC alphabet")
    model = encoder(Path(state["base"]), state["weights"])
    head = (factory or classifier)(state["width"], state["alphabet"])
    head.load_state_dict(state["head"])
    return model, head.eval(), state["alphabet"]


@torch.no_grad()
def detect(audio, checkpoint, factory=None):
    model, head, alphabet = restore(checkpoint, checkpoint.stat().st_mtime_ns, factory)
    return decode(head(features(model, audio)), alphabet)


def batch(values, plan, alphabet):
    lengths = torch.tensor(list(map(len, values)))
    inputs = nn.utils.rnn.pad_sequence(values, batch_first=True)
    targets = []
    for row, length in zip(plan, lengths):
        if isinstance(alphabet, str):
            text = " ".join(row["words"])
            if any(c not in alphabet[1:] for c in text):
                raise ValueError(f"{row['id']} unknown CTC character in {text!r}")
            target = [alphabet.index(c) for c in text]
        else:
            target = alphabet.encode(row["words"])
        if len(target) + sum(a == b for a, b in zip(target, target[1:])) > length:
            raise ValueError(f"{row['id']} insufficient CTC frames")
        targets.append(target)
    sizes = torch.tensor(list(map(len, targets)))
    labels = torch.tensor([c for target in targets for c in target], dtype=torch.long)
    return inputs, lengths, labels, sizes


def fit(values, plan, steps, lr):
    inputs, lengths, labels, sizes = batch(values, plan, ALPHABET)
    head = classifier(inputs.size(-1))
    optimizer = torch.optim.AdamW(head.parameters(), lr=lr)
    history = []
    for step in range(steps + 1):
        logits = head(inputs)
        loss = nn.functional.ctc_loss(logits.log_softmax(-1).transpose(0, 1), labels,
                                      lengths, sizes, reduction="sum") / len(plan)
        if not torch.isfinite(loss):
            raise ValueError(f"nonfinite CTC loss at step {step}")
        if step % 10 == 0 or step == steps:
            exact = sum(decode(x[:n]) == r["words"] for x, n, r in zip(logits, lengths, plan))
            history.append(dict(step=step, loss=loss.item(), exact=exact))
            if exact == len(plan) or step == steps:
                break
        optimizer.zero_grad()
        loss.backward()
        optimizer.step()
    return head, history


def run(base, folder):
    start = perf_counter()
    config = json.loads((folder / "config.json").read_text())
    torch.manual_seed(config["seed"])
    torch.set_num_threads(2)
    plan = json.loads((folder / "plan.json").read_text())
    model = encoder(base, config["weights"])
    audio = [np.load(folder.parent / (r["id"] + ".npy")) for r in plan]
    values = [features(model, clip) for clip in audio]
    del model
    encoded = perf_counter()
    head, history = fit(values, plan, config["steps"], config["lr"])
    trained = perf_counter()
    path = folder / "head.pt"
    torch.save(dict(head=head.state_dict(), base=str(base), weights=config["weights"],
                    alphabet=ALPHABET, width=values[0].size(-1)), path)
    predictions = [dict(row, prediction=detect(clip, path)) for row, clip in zip(plan, audio)]
    metrics = dict(initial_loss=history[0]["loss"], loss=history[-1]["loss"],
                   steps_used=history[-1]["step"], encode_seconds=encoded-start,
                   train_seconds=trained-encoded, reload_seconds=perf_counter()-trained,
                   exact=sum(r["prediction"] == r["words"] for r in predictions))
    for name, data in (("metrics", metrics), ("history", history), ("predictions", predictions)):
        (folder / f"{name}.json").write_text(json.dumps(data, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))


def checksum(rows):
    return hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()


def load_head(checkpoint, factory=None):
    state = torch.load(checkpoint, map_location="cpu", weights_only=True)
    head = (factory or classifier)(state["width"], state["alphabet"])
    head.load_state_dict(state["head"])
    return head.eval()


@torch.no_grad()
def scores(features, checkpoint, factory=None):
    return load_head(checkpoint, factory)(torch.as_tensor(features)).numpy()
