from pathlib import Path

import numpy as np

from approaches.tinyasr.facade import predict_weights
from .internal.runtime import exported_weights


def predict(clips: np.ndarray, *, state, cache) -> list[dict]:
    return bind_export(cache)(clips, state=state, cache=cache)


def bind_export(cache, manifest_sha256=None):
    weights, sha256 = exported_weights(Path(cache) / "finetuned", manifest_sha256)

    def predict_export(clips, *, state, cache):
        return predict_weights(clips, cache=cache, weights=weights, sha256=sha256)

    return predict_export
