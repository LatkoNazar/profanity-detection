from pathlib import Path

import numpy as np

from approaches.tinyasr.facade import predict_weights
from .internal.runtime import exported_weights


def predict(clips: np.ndarray, *, state, cache) -> list[dict]:
    weights, sha256 = exported_weights(Path(cache) / "finetuned")
    return predict_weights(clips, cache=cache, weights=weights, sha256=sha256)
