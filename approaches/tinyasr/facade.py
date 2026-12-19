import argparse
from pathlib import Path

import numpy as np

from modules.corpus.facade import contains_core
from .internal import model


def predict(clips: np.ndarray, *, state, cache) -> list[dict]:
    return predict_weights(clips, cache=cache)


def predict_weights(clips: np.ndarray, *, cache, weights: Path | None = None, sha256: str | None = None):
    if clips.shape[1:] != (16000,) or clips.dtype != np.float32 or not np.isfinite(clips).all():
        raise ValueError("TinyASR expects finite float32 clips of shape (N, 16000)")
    model_id = model.REVISION if weights is None else f"tinyasr_finetuned:{sha256}"
    return [
        {"label": int(contains_core(text)), "text": text, "model_id": model_id}
        for text in model.transcribe(clips, Path(cache), weights, sha256)
    ]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--download", required=True, type=Path, metavar="CACHE")
    model.download(parser.parse_args().download)
