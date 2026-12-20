import hashlib

import numpy as np

from shared.audio.facade import augment
from .model import checksum, digest
from .v2 import original

VARIANTS = ("original", "gain", "noise", "bass", "speed")
RECIPE = "v1: gain -4dB, PCG64 Gaussian SNR20dB, RBJ low shelf 200Hz +4dB S1, polyphase 20/21 Kaiser5, peak limit by scaling"


def assign(rows, positives, seed, epoch):
    ordered = sorted(positives, key=lambda r: checksum([seed, r["id"]]))
    variants = {r["id"]: VARIANTS[(i + epoch) % len(VARIANTS)] for i, r in enumerate(ordered)}
    background = iter([r for r in rows if r["id"] not in variants])
    for r in positives:
        variants[next(background)["id"]] = variants[r["id"]]
    return [dict(r, variant=variants[r["id"]]) for r in rows]


def transformed(audio, row, seed):
    pcm = row.get("pcm_sha256", row["id"])
    variant = row.get("variant", "original")
    if variant == "original":
        return pcm, audio
    rng_seed = int(checksum([seed, pcm]), 16)
    values = augment(audio, recipe=variant, seed=rng_seed)
    return checksum([RECIPE, variant, rng_seed, hashlib.sha256(values).hexdigest()]), values


def verified_pcm(root, row):
    pcm = row.get("pcm_sha256", row["id"])
    for series in ("direct008", "direct007"):
        path = root / "runs" / series / "pcm" / f"{pcm}.npy"
        if path.is_file():
            audio = np.load(path)
            samples = (audio * 32768).astype("<i2")
            if (audio.ndim != 1 or audio.dtype != np.float32
                    or hashlib.sha256(samples).hexdigest() != pcm
                    or not np.array_equal(samples.astype("float32") / 32768, audio)):
                raise ValueError(f"changed PCM cache {pcm}")
            return audio
    return original(root, row)


def prepare_variant(root, row, seed, folder, cache):
    key, values = transformed(verified_pcm(root, row), row, seed)
    target = cache / f"{key}.npy"
    if target.exists():
        stamp = target.with_suffix(".sha256")
        if not stamp.is_file() or digest(target) != stamp.read_text().strip():
            raise ValueError(f"invalid feature cache {key}")
    else:
        np.save(folder / key, values)
    return dict(row, feature_key=key, transformed_samples=len(values),
                transformed_sha256=hashlib.sha256(values).hexdigest())
