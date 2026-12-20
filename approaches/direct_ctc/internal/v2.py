import hashlib
import json

import numpy as np
import soundfile as sf

from .balanced import checksum, dataset
from .data import protected, read_pcm, records
from .model import V2_ALPHABET, digest

VALIDATION = "runs/direct007/1418201713c244ae87f35e861259a100/results/validation.json"
LOCK = {
    "validation": "c1d8b0f5711994656b3e1771dd787c90acca431bd45bd2b5b7c67f60b30630db",
    "manifest": "f3c1cc2462982509dbfb16bc617e8cdc19dfd60f8d508562116253d452db5c69",
    "sources": "27bc93229c1aadfb2ac7588bc5e36b13700483f171767b23d7da529978a0ee38",
    "windows": "8b7514f64ee1243c1977ea8c082f202e23c1409ef736ec8dc5f9ad03e8fc7bc9",
    "edges": "f7d24a3a3eccd03e750e4866f348f2efefb5887cb0bd7698d684fc77c4be30e2",
}


def original(root, row):
    audio = row.get("audio")
    if not audio:
        return read_pcm(root, row)
    if "clip" in audio:
        path = root / audio["clip"]
        if digest(path) != audio["flac_sha256"]:
            raise ValueError(f"{row['id']} changed clip")
        pcm, rate = sf.read(path, dtype="int16")
    else:
        samples = np.load(root / audio["path"])
        pcm, rate = (samples * 32768).astype("<i2"), audio["rate"]
        if not np.array_equal(samples, pcm.astype("float32") / 32768):
            raise ValueError(f"{row['id']} invalid original")
    if (rate != 16000 or pcm.shape != (audio["frames"],)
            or hashlib.sha256(pcm.astype("<i2")).hexdigest() != audio["pcm_sha256"]):
        raise ValueError(f"{row['id']} inconsistent PCM")
    return pcm.astype("float32") / 32768


def load(root, manifest, validation):
    files = dict(validation=validation, manifest=manifest, sources=manifest.with_name("sources.json"),
                 windows=manifest.with_name("windows.jsonl"), edges=root / "runs/edge_probe/windows.jsonl")
    for name, path in files.items():
        if digest(path) != LOCK[name]:
            raise ValueError(f"changed Dataset v2 {name}")
    full = dataset(root)
    if json.loads(validation.read_text()) != full["validation"]:
        raise ValueError("changed validation")
    if checksum(full["negative"]) != "591bd13473ed57dea763821cfd0bccb6a7663c9f9f1cbc7e69b763531807557a":
        raise ValueError("changed background pool")
    prior = {r["id"]: r for r in full["positive"]}
    groups, seen = protected(root / "data/experiment")
    seen.update(full["duplicate_pcm_excluded"])
    seen.update(r["id"] for r in full["negative"] + full["validation"])
    edges = {r["id"]: r for r in records(files["edges"])}
    windows = {r["id"]: r for r in records(files["windows"]) if r["id"] in edges}
    positives = []
    for row in records(manifest):
        key = row["id"]
        pcm = row["audio"]["pcm_sha256"]
        if pcm in seen or row["group"] in groups:
            raise ValueError(f"{key} duplicate or protected")
        seen.add(pcm)
        label = row["profanity"]
        words = [w.casefold() for w in label["words"]]
        if not words or set(" ".join(words)).difference(V2_ALPHABET[1:]):
            raise ValueError(f"{key} invalid CTC target")
        if row["origin"] == "007":
            if prior.pop(key) != row["original"]:
                raise ValueError(f"{key} inconsistent prior")
            extra = dict(edge="missing", audio_checked=row["original"]["audio_checked"])
        else:
            edge = edges.pop(key)
            source = windows[key]
            extra = dict(edge=edge["kind"], edge_flags=edge["flags"], timing_flags=source["timing_flags"],
                         audio_checked=source["audio_checked"], review=source["profanity"]["review"],
                         provenance=source["provenance"], rights="unverified")
        original(root, row)
        positives.append(dict(row, **extra, pcm_sha256=pcm, words=words,
                              quality="weak" if label["quality"] == "weak" else "agreed"))
    if prior or edges or len(positives) != 3276:
        raise ValueError("incomplete Dataset v2")
    return dict(full, positive=positives, version="v2", hashes=LOCK.copy())
