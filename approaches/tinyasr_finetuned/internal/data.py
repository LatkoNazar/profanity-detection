import csv
import hashlib
import io
import json
import re
import tempfile
from collections import Counter, defaultdict
from itertools import groupby, islice, zip_longest
from pathlib import Path

import pyarrow.parquet as pq
import soundfile as sf

from modules.corpus.facade import contains_core


def candidates(root, manifest):
    with manifest.open() as stream:
        frozen = {row["group"] for row in csv.DictReader(stream) if row["split"] == "val"}
    if not frozen or "" in frozen:
        raise ValueError("Missing validation recordings")
    excluded = set()
    pool = []
    for path in sorted((root / "index").glob("*.jsonl")):
        lang, shard = path.stem.split("-", 1)
        if lang not in ("uk", "ru"):
            continue
        with path.open() as stream:
            for item in map(json.loads, stream):
                if item["source"] in frozen:
                    excluded.add(item["pcm_sha256"])
                elif (item["selected"] and item["origin"] == "verified"
                      and 1000 <= item["duration_ms"] <= 30500
                      and (item["category"] == "background"
                           or item["category"] == "core" and item["agreement"])):
                    pool.append(dict(item, lang=lang, shard=root / lang / f"{shard}.parquet"))
    unique = {}
    for item in pool:
        key = item["pcm_sha256"]
        if key not in excluded:
            unique.setdefault(key, item)
    return [unique[key] for key in sorted(unique)]


def split(pool, fixed):
    reserved = set()
    for lang in ("uk", "ru"):
        counts = Counter(i["source"] for i in pool if i["lang"] == lang and i["category"] == "core")
        if len(counts) > 1:
            reserved.add(min(counts, key=lambda s: (abs(counts[s] - 3), counts[s], s)))
    if fixed:
        lookup = {i["pcm_sha256"]: i for i in pool}
        if set(fixed) - lookup.keys():
            raise ValueError("Missing parent dev phrases")
        fixed_dev = [lookup[key] for key in fixed]
        reserved = {i["source"] for i in fixed_dev}
    if not reserved:
        raise ValueError("Need separate recordings with verified core phrases")
    dev = defaultdict(list)
    train = defaultdict(list)
    for item in pool:
        target = dev if item["source"] in reserved else train
        target[item["category"], item["lang"]].append(item)
    return fixed_dev if fixed else [i for bucket in dev.values() for i in bucket[:4]], train


def balanced(train, used):
    buckets = [[i for i in train[category, lang] if i["pcm_sha256"] not in used]
               for category in ("core", "background") for lang in ("uk", "ru")]
    return (i for batch in zip_longest(*buckets) for i in batch if i)


def extract(directory, item, row):
    text = (row["reference"] or "").strip()
    hypothesis = row["hypothesis"] or ""
    shared = set(re.findall("[а-яёіїєґ]+", text.lower())) & set(re.findall("[а-яёіїєґ]+", hypothesis.lower()))
    if item["category"] == "core":
        valid = any(map(contains_core, shared))
    else:
        valid = not contains_core(text + " " + hypothesis)
    if (not text or not hypothesis.strip() or not row["selected"] or row["group"] != "verified"
            or row["clip_id"] != item["clip"] or row["recording_id"] != item["source"]
            or not valid):
        raise ValueError(f"Stale transcript index for {item['clip']}")
    raw = row["audio"]["bytes"]
    with sf.SoundFile(io.BytesIO(raw)) as audio:
        if (audio.format != "FLAC" or audio.samplerate != 16000 or audio.channels != 1
                or not 16000 <= audio.frames <= 488000):
            raise ValueError(f"Invalid phrase audio for {item['clip']}")
        key = hashlib.sha256(audio.read(dtype="int16").astype("<i2", copy=False)).hexdigest()
    if key != item["pcm_sha256"]:
        raise ValueError(f"Stale audio for {item['clip']}")
    path = f"audio/{key}.flac"
    (directory / path).write_bytes(raw)
    return dict(id=key, audio=path, text=text, lang=item["lang"], group=item["source"])


def write_split(directory, name, items):
    def location(item):
        return item["shard"], item["rg"]

    records = {}
    columns = ["clip_id", "recording_id", "selected", "group", "reference", "hypothesis", "audio"]
    for (path, rg), batch in groupby(sorted(items, key=location), key=location):
        with pq.ParquetFile(path) as shard:
            table = shard.read_row_group(rg, columns=columns)
            for item in batch:
                records[item["pcm_sha256"]] = extract(directory, item, table.slice(item["row"], 1).to_pylist()[0])
    with (directory / f"{name}.jsonl").open("w") as stream:
        for item in items:
            print(json.dumps(records[item["pcm_sha256"]], ensure_ascii=False), file=stream)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prepare(root, manifest, output, limit, parent=None):
    if output.exists() or limit < 1:
        raise ValueError("Use a new output directory and a positive limit")
    snapshot = dict(manifest_sha256=digest(manifest), parent_sha256=None)
    used = set()
    fixed = []
    if parent:
        previous = json.loads((parent / "snapshot.json").read_text())
        snapshot["parent_sha256"] = digest(parent / "snapshot.json")
        if previous["manifest_sha256"] != snapshot["manifest_sha256"]:
            raise ValueError("Changed evaluation manifest")
        for name in ("dev", "train"):
            if previous[f"{name}_sha256"] != digest(parent / f"{name}.jsonl"):
                raise ValueError(f"Changed parent {name} split")
        used.update(previous["train_ids"])
        previous_batch = {json.loads(line)["id"] for line in (parent / "train.jsonl").read_text().splitlines()}
        if not previous_batch or not previous_batch <= used:
            raise ValueError("Incomplete parent training history")
        fixed = [json.loads(line)["id"] for line in (parent / "dev.jsonl").read_text().splitlines()]
        if not fixed or used.intersection(fixed):
            raise ValueError("Invalid parent dev split")
    dev, train = split(candidates(root, manifest), fixed)
    fresh = list(islice(balanced(train, used), limit))
    if not fresh:
        raise ValueError("No new training phrases")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        directory = Path(tmp)
        (directory / "audio").mkdir()
        write_split(directory, "dev", dev)
        snapshot["dev_sha256"] = digest(directory / "dev.jsonl")
        if parent and snapshot["dev_sha256"] != previous["dev_sha256"]:
            raise ValueError("Changed dev transcripts")
        write_split(directory, "train", fresh)
        snapshot["train_sha256"] = digest(directory / "train.jsonl")
        snapshot["train_ids"] = sorted(used.union(i["pcm_sha256"] for i in fresh))
        (directory / "snapshot.json").write_text(json.dumps(snapshot, indent=2) + "\n")
        directory.rename(output)
