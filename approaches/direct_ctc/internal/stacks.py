import hashlib
from contextlib import ExitStack

import numpy as np
import torch

from .model import encoder, feature_key, features
from .series import path


def audio(root, key):
    for series in ("direct007", "direct008"):
        source = root / "runs" / series / "pcm" / (key + ".npy")
        if source.exists():
            values = np.load(source)
            if hashlib.sha256((values * 32768).astype("<i2")).hexdigest() != key:
                raise ValueError(f"PCM mismatch {key}")
            return values
    raise FileNotFoundError(key)


@torch.no_grad()
def extract(root, rows, weights, cache):
    model = encoder(root / "checkpoints", weights).cuda()
    outputs = {}
    errors = []
    captured = []

    def capture(module, inputs, result):
        captured.append(model.encoder.downsample_output(result)[:, 0].cpu())

    with ExitStack() as stack:
        for layer in model.encoder.encoders:
            stack.enter_context(layer.register_forward_hook(capture))
        for row in rows:
            captured.clear()
            merged = features(model, audio(root, feature_key(row))).cpu()
            reference = torch.from_numpy(np.load(path(cache, row)))
            if merged.shape != reference.shape or not (merged - reference).norm() < .01 * reference.norm():
                raise ValueError(f"feature mismatch {row['id']}")
            errors.append(((merged - reference).norm() / reference.norm()).item())
            if len(captured) != 6 or any(len(x) != len(merged) for x in captured):
                raise ValueError("TinyASR stack length mismatch")
            outputs[row["id"]] = (*captured, merged)
    return outputs, max(errors)
