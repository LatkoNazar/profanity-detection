import argparse
import hashlib
import os
import subprocess
from pathlib import Path

import numpy as np
import soundfile as sf


def read_clip(path, expected=None):
    pcm, rate = sf.read(path, dtype="int16")
    if rate != 16000 or pcm.ndim != 1 or not pcm.size:
        raise ValueError(f"expected mono 16 kHz audio at {path}")
    if expected is not None and hashlib.sha256(pcm.astype("<i2")).hexdigest() != expected:
        raise ValueError(f"PCM hash mismatch at {path}")
    start = max(0, (len(pcm) - 16000) // 2)
    clip = pcm[start:start + 16000]
    pad = 16000 - len(clip)
    return np.pad(clip.astype("float32") / 32768, (pad // 2, pad - pad // 2))


def record(path, *, seconds=1):
    path = Path(path)
    if path.suffix.lower() != ".wav" or not isinstance(seconds, int) or seconds < 1:
        raise ValueError("expected a WAV output and positive whole seconds")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as stream:
        try:
            raw = subprocess.run(
                ["arecord", "-q", "-t", "raw", "-f", "S16_LE", "-r", "16000",
                 "-c", "1", "-d", str(seconds)],
                stdout=subprocess.PIPE, check=True, timeout=seconds + 10,
            ).stdout
            if len(raw) != 32000 * seconds:
                raise ValueError("incomplete microphone recording")
            sf.write(stream, np.frombuffer(raw, dtype="<i2"), 16000, format="WAV")
        except BaseException:
            path.unlink(missing_ok=True)
            raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["record"])
    parser.add_argument("--output", required=True)
    parser.add_argument("--seconds", type=int, default=1)
    args = parser.parse_args()
    record(args.output, seconds=args.seconds)
