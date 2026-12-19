import argparse
from pathlib import Path

import numpy as np

from modules.corpus.facade import contains_core
from .internal import model


def predict(clips: np.ndarray, *, state, cache) -> list[dict]:
    if clips.shape[1:] != (16000,) or clips.dtype != np.float32 or not np.isfinite(clips).all():
        raise ValueError("TinyASR expects finite float32 clips of shape (N, 16000)")
    return [
        {"label": int(contains_core(text)), "text": text, "model_id": model.REVISION}
        for text in model.transcribe(clips, Path(cache))
    ]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--download", required=True, type=Path, metavar="CACHE")
    model.download(parser.parse_args().download)
