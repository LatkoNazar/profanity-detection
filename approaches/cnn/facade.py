import json
from pathlib import Path

import numpy as np
import torch
from scipy.special import expit

from shared.training.facade import execute

from .internal.model import fit, logits


def train(manifest, state, *, limit=64, epochs=5, seed=42, fresh=False, dry_run=False):
    return execute(
        manifest, state, limit=limit, epochs=epochs, seed=seed, fresh=fresh, dry_run=dry_run,
        fit=fit, experiment="speech-pilot", checkpoint_name="model.pt",
        model_params=dict(model="logmel-cnn-v1", torch=torch.__version__, lr=0.002, batch_size=16),
    )


def predict(clips, *, state, cache=None):
    if clips.dtype != np.float32 or clips.ndim != 2 or clips.shape[1] != 16000:
        raise ValueError("expected float32 clips of shape (N, 16000)")
    if not len(clips):
        return []
    state = Path(state)
    run = json.loads((state / "best.json").read_text())["run_id"]
    values = logits(state / "runs" / run / "model.onnx", clips)
    return [
        {"model_id": run, "score": float(expit(float(value))), "label": int(value >= 0)}
        for value in values
    ]
