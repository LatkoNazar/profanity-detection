import csv
import hashlib
import json

import numpy as np
import soundfile as sf

from .labels import derive


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def records(path):
    with path.open() as stream:
        yield from map(json.loads, stream)


def index(rows):
    result = {}
    for row in rows:
        if row["id"] in result:
            raise ValueError(f"duplicate ID {row['id']}")
        result[row["id"]] = row
    return result


def verify_pcm(root, row):
    audio = row["audio"]
    key = audio["pcm_sha256"]
    if row["origin"] == "007":
        if key != row["id"]:
            raise ValueError(f"PCM identity {key}")
        samples = np.load(root / audio["path"])
        pcm = (samples * 32768).round().clip(-32768, 32767).astype("<i2")
        if not np.array_equal(samples, pcm.astype("float32") / 32768):
            raise ValueError(f"invalid PCM {key}")
        rate = 16000
    else:
        path = root / audio["clip"]
        if digest(path) != audio["flac_sha256"]:
            raise ValueError(f"FLAC hash {key}")
        pcm, rate = sf.read(path, dtype="int16")
        source, hz = sf.read(root / audio["path"], start=audio["start_frame"],
                             stop=audio["end_frame"], dtype="int16")
        if hz != rate or not np.array_equal(source, pcm):
            raise ValueError(f"window PCM {key}")
    if (rate != 16000 or audio["rate"] != rate or pcm.shape != (audio["frames"],)
            or not pcm.any() or hashlib.sha256(pcm.astype("<i2")).hexdigest() != key):
        raise ValueError(f"invalid PCM {key}")


def controls(root, paths, phrases):
    groups, pcm, rows = set(), set(), []
    for split in ("control", "dev"):
        held = json.loads(paths[split].read_bytes())
        for source in index(held).values():
            if source["group"] in groups or source["id"] in pcm:
                raise ValueError(f"control overlap {source['id']}")
            rows.append(dict(id=source["id"], group=source["group"], split=split, original=source,
                             words=derive(split, source, phrases), status="derived_only", training_allowed=False))
        groups.update(r["group"] for r in held)
        pcm.update(r["id"] for r in held)
    for r in records(paths["legacy"]):
        if r["split"] != "pool":
            groups.add(r["group"])
            pcm.add(r["id"])
    experiment = root / "data/experiment"
    for folder in (experiment, experiment / "balanced"):
        if folder.exists():
            paths[str(folder.relative_to(root))] = folder / "manifest.csv"
            paths[str(folder.relative_to(root)) + "/provenance"] = folder / "provenance.json"
            provenance = json.loads((folder / "provenance.json").read_bytes())
            with (folder / "manifest.csv").open() as stream:
                for r in csv.DictReader(stream):
                    if r["split"] in ("dev", "val"):
                        groups.add(r["group"])
                        pcm.add(provenance[r["id"]]["pcm_sha256"])
    if experiment.exists():
        paths["research"] = experiment / "research01-full/dev.jsonl"
        for r in records(paths["research"]):
            groups.add(r["group"])
            pcm.add(r["id"])
    return rows, groups, pcm


def positives(root, combined, windows, edges, phrases, held_groups, reserved):
    result = []
    for row in index(records(combined)).values():
        key = row["id"]
        pcm = row["audio"]["pcm_sha256"]
        if row["group"] in held_groups or pcm in reserved or key in reserved:
            raise ValueError(f"held or duplicate PCM/group {key}")
        reserved.add(pcm)
        if row["origin"] == "007":
            source = row["original"]
        elif row["origin"] == "v2":
            window = windows[key]
            if window["audio"] != row["audio"] or window["n"] != row["n"]:
                raise ValueError(f"window mismatch {key}")
            source = {**window, **window["profanity"]}
            row["original"] = window
            row["edge"] = edges.pop(key)
            row["rights"] = "unverified"
        else:
            raise ValueError(f"unknown origin {key}")
        if (not source["words"] or source["id"] != key or row["group"] != source["group"]
                or any(source[k] != row["profanity"][k] for k in ("words", "source"))):
            raise ValueError(f"positive mismatch {key}")
        row["words"] = derive("train", source, phrases)
        verify_pcm(root, row)
        result.append((row, source))
    if edges:
        raise ValueError("unmatched timing evidence")
    if phrases:
        raise ValueError(f"unmatched phrases {list(phrases)}")
    return result


def attach(root, stock, pairs, combined_hash, model):
    by_id = index(records(stock))
    runtime = next(iter(by_id.values()))["runtime"]
    files = {"runs/tinyasr/" + name for name in ("tinyasr.wasm", "silero_vad.onnx.gz", "en-ru-uk.tzf.gz")}
    if (runtime["model"] != model or runtime["input_sha256"] != combined_hash
            or set(runtime["assets_sha256"]) != files
            or any(digest(root / path) != sha for path, sha in runtime["assets_sha256"].items())):
        raise ValueError("stock model or input hash mismatch")
    if by_id.keys() != {r["id"] for r, _ in pairs}:
        raise ValueError("stock IDs mismatch")
    for row, source in pairs:
        entry = by_id[row["id"]]
        expected = {**row, **row["audio"], **row["profanity"], "runtime": runtime, "n": source["n"]}
        if any(entry[k] != expected[k] for k in (
                "origin", "group", "words", "quality", "source", "n", "pcm_sha256", "frames", "rate", "runtime")):
            raise ValueError(f"stock linkage {row['id']}")
    return by_id, runtime
