import json
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .beam import decode_frames, trie


FRAME_SAMPLES = 640


@dataclass(frozen=True)
class StreamFrames:
    hop: int
    history: int
    warmup: int
    right: int
    end_blanks: int
    padding: int = 0


STANDARD = StreamFrames(hop=8, history=96, warmup=16, right=6, end_blanks=6)
LOW_LATENCY = StreamFrames(hop=3, history=36, warmup=12, right=6, end_blanks=2, padding=8)


def samples(audio):
    x = np.asarray(audio, dtype=np.float32)
    if x.ndim != 1 or not np.isfinite(x).all():
        raise ValueError("Expected finite mono samples at 16 kHz")
    return x


def fbank(x, window, filters):
    padded = np.pad(x, (120, 200), mode="symmetric")
    frames = np.lib.stride_tricks.sliding_window_view(padded, 400)[::160]
    centered = frames - frames.mean(axis=1, keepdims=True)
    centered[:, 1:] -= 0.97 * centered[:, :-1]
    centered[:, 0] *= 0.03
    spectrum = np.abs(np.fft.rfft(centered * window, n=512)) ** 2
    bands = np.einsum("tf,fb->tb", spectrum.astype("f"), filters)
    return np.log(np.maximum(bands, np.finfo(np.float32).eps)).astype("f")


class Detector:
    def __init__(self, path, *, threshold=None, low_latency=False):
        import onnxruntime as ort

        self._frames = LOW_LATENCY if low_latency else STANDARD
        root = Path(path)
        config = json.loads((root / "config.json").read_text(encoding="utf-8"))
        if config["sample_rate"] != 16000:
            raise ValueError("Model requires a different sample rate")
        self.alphabet = config["alphabet"]
        self.lexicon = trie(config["vocabulary"], self.alphabet)
        self.threshold = config["threshold"] if threshold is None else threshold
        if not 0 < self.threshold < 1:
            raise ValueError("Threshold must be strictly between zero and one")
        self.cutoff = math.log(self.threshold / (1 - self.threshold))
        with np.load(root / "fbank.npz") as fb:
            self.window = fb["window"]
            self.filters = fb["filters"]
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2 if low_latency else 1
        self.session = ort.InferenceSession(str(root / "model.onnx"), options,
                                            providers=["CPUExecutionProvider"])

    @property
    def block_samples(self):
        return self._frames.hop * FRAME_SAMPLES

    def _infer(self, x):
        if len(x) < 6400:
            x = np.pad(x, (0, 6400 - len(x)))
        features = fbank(x, self.window, self.filters)
        logits, presence = self.session.run(["logits", "presence"], {"features": features[None]})
        return logits[0], presence.reshape(-1)

    def _words(self, logits):
        shifted = np.asarray(logits, dtype=np.float64)
        shifted = shifted - shifted.max(axis=1, keepdims=True)
        frames = shifted - np.log(np.exp(shifted).sum(axis=1, keepdims=True))
        return decode_frames(frames.tolist(), self.alphabet, self.lexicon)

    def clip(self, audio):
        x = samples(audio)
        if not x.size:
            return []
        logits, presence = self._infer(x)
        return self._words(logits) if presence.max() >= self.cutoff else []

    def stream(self, chunks):
        pending = []
        passed = False
        blanks = 0
        for logits, confident in self._mature_frames(chunks):
            for frame in logits:
                blank = frame.argmax() == 0
                if not pending and blank:
                    continue
                pending.append(frame)
                passed |= confident
                blanks = blanks + 1 if blank else 0
                if blanks >= self._frames.end_blanks or len(pending) >= 150:
                    if passed:
                        yield from self._words(pending)
                    pending.clear()
                    passed = False
                    blanks = 0
        if pending and passed:
            yield from self._words(pending)

    def _mature_frames(self, chunks):
        consumed = 0
        for x, offset, final in windows(chunks, self._frames):
            pad = self._frames.padding * FRAME_SAMPLES
            logits, presence = self._infer(np.pad(x, (0, pad)) if pad else x)
            stop = len(logits) if final else max(0, len(logits) - self._frames.right)
            if pad:
                stop = min(stop, math.ceil(len(x) / FRAME_SAMPLES))
            start = consumed - offset
            if start < stop:
                yield logits[start:stop], bool(presence.max() >= self.cutoff)
                consumed = offset + stop


def windows(chunks, frames):
    hop = frames.hop * FRAME_SAMPLES
    audio = np.empty(frames.history * FRAME_SAMPLES, dtype=np.float32)
    offset = filled = 0
    for chunk in chunks:
        remaining = samples(chunk)
        while remaining.size:
            if filled == len(audio):
                audio[:-hop] = audio[hop:]
                filled -= hop
                offset += frames.hop
            count = min(hop - filled % hop, len(remaining))
            audio[filled:filled + count] = remaining[:count]
            filled += count
            remaining = remaining[count:]
            if filled >= frames.warmup * FRAME_SAMPLES and filled % hop == 0:
                yield audio[:filled], offset, False
    if filled:
        yield audio[:filled], offset, True
