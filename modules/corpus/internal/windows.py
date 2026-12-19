import csv
import hashlib
import io
import json
import re
from collections import Counter
from itertools import groupby

import numpy as np
import pyarrow.parquet as pq
import soundfile as sf


RATE = 16000
SIZE = 25600
FIELDS = ["id", "path", "label", "group", "split"]


def digest(pcm):
    return hashlib.sha256(pcm.astype("<i2", copy=False)).hexdigest()


def load(output):
    manifest = output / "manifest.csv"
    if not manifest.exists():
        return [], {}
    with manifest.open() as stream:
        rows = list(csv.DictReader(stream))
    metadata = json.loads((output / "provenance.json").read_text())
    records = {}
    groups = {}
    for row in rows:
        key = row["id"]
        if (key in records or not re.fullmatch("[0-9a-f]{64}", key)
                or row["path"] != f"windows/{key}.flac" or row["label"] not in ("0", "1")
                or row["split"] not in ("train", "val")
                or groups.setdefault(row["group"], row["split"]) != row["split"]
                or metadata[key]["manifest"] != row):
            raise ValueError(f"Invalid manifest entry: {row}")
        with sf.SoundFile(output / row["path"]) as audio:
            if (audio.channels != 1 or audio.samplerate != RATE or audio.frames != SIZE
                    or audio.format != "FLAC" or digest(audio.read(dtype="int16")) != key):
                raise ValueError(f"Invalid window: {key}")
        records[key] = metadata[key]
    if set(groups.values()) != {"train", "val"}:
        raise ValueError("Incomplete split")
    return rows, records


def candidates(root, used):
    for index in sorted((root / "index").glob("*.jsonl")):
        language, shard = index.stem.split("-", 1)
        with index.open() as stream:
            for line in stream:
                item = json.loads(line)
                if item["clip"] in used:
                    continue
                core = [event for event in item["events"] if event[2] == "core"
                        and 0 <= event[3] <= event[4] <= item["duration_ms"] + 10]
                if not core and not (item["selected"] and item["category"] in ("near", "background")):
                    continue
                event = min(core, key=lambda e: e[-1] != "both", default=None)
                yield dict(item, shard=f"{language}/{shard}.parquet", event=event)


def holdout(items):
    sources = {i["source"] for i in items if not i["event"]}
    counts = {}
    for item in items:
        if item["event"] and item["event"][-1] == "both" and item["source"] in sources:
            language = item["shard"].split("/")[0]
            counts.setdefault(language, Counter())[item["source"]] += 1
    reserved = {min(c, key=lambda s: (-c[s], s)) for c in counts.values()}
    chosen = set()
    for language in sorted(counts):
        c = counts[language]
        ranked = sorted(c.keys() - reserved, key=lambda s: (-c[s], s))
        quota = min(6, max(3, len(c) // 3)) if len(counts) > 1 else 6
        target = sum(c.values()) / 5
        for _ in range(min(quota, len(ranked))):
            source = next((s for s in ranked if c[s] <= target), ranked[-1])
            chosen.add(source)
            ranked.remove(source)
            target -= c[source]
    if len(chosen) < 3:
        raise ValueError("Need three validation recordings plus training recordings per language")
    return chosen


def window(item, row):
    if item["clip"] != row["clip_id"]:
        raise ValueError(f"Stale index: {item['clip']}")
    center = item["duration_ms"] * 8
    if item["event"]:
        center = sum(item["event"][3:5]) * 8
    elif item["category"] == "near":
        for word in row["words"] or []:
            if set(re.findall("[а-яёіїєґa-z]+", word["word"].lower())) & set(item["similar"]):
                center = round((word["start"] + word["end"]) * RATE / 2)
                break
        else:
            return None
    with sf.SoundFile(io.BytesIO(row["audio"]["bytes"])) as audio:
        if audio.channels != 1 or audio.samplerate != RATE:
            raise ValueError(f"Unexpected audio format: {item['clip']}")
        pcm = audio.read(dtype="int16")
    if digest(pcm) != item["pcm_sha256"]:
        raise ValueError(f"Stale audio: {item['clip']}")
    start = center - SIZE // 2
    item["offset_samples"] = start
    crop = pcm[max(start, 0):start + SIZE]
    left = max(0, -start)
    return np.pad(crop, (left, SIZE - left - len(crop)))


def extract(root, items):
    def location(item):
        return item["shard"], item["rg"]

    for (shard, rg), batch in groupby(sorted(items, key=location), location):
        with pq.ParquetFile(root / shard) as file:
            table = file.read_row_group(rg, columns=["clip_id", "audio", "words"])
            for item in batch:
                pcm = window(item, table.slice(item["row"], 1).to_pylist()[0])
                if pcm is not None:
                    yield item, pcm


def assemble(root, output):
    rows, records = load(output)
    used = {record["clip"] for record in records.values()}
    items = list(candidates(root, used))
    held = {r["group"] for r in rows if r["split"] == "val"} if rows else holdout(items)
    (output / "windows").mkdir(exist_ok=True, parents=True)

    def add(item, pcm, split):
        key = digest(pcm)
        if key in records or item["clip"] in used:
            return False
        row = dict(id=key, path=f"windows/{key}.flac", label=str(int(bool(item["event"]))),
                   group=item["source"], split=split)
        sf.write(output / row["path"], pcm, RATE, subtype="PCM_16")
        records[key] = dict(item, manifest=row)
        rows.append(row)
        used.add(item["clip"])
        return True

    for split in (["train"] if rows else ["val", "train"]):
        pool = [i for i in items if (i["source"] in held) == (split == "val")]
        positives = [i for i in pool if i["event"] and (split == "train" or i["event"][-1] == "both")]
        needed = sum(add(item, pcm, split) for item, pcm in extract(root, positives))
        if not needed and not any(r["split"] == split for r in rows):
            raise ValueError(f"No positives in {split}")
        negatives = sorted((i for i in pool if not i["event"]),
                           key=lambda i: (i["category"] != "near", hashlib.sha256(i["clip"].encode()).digest()))
        while needed:
            if not negatives:
                raise ValueError(f"Insufficient selected negatives in {split}")
            batch, negatives = negatives[:needed], negatives[needed:]
            for item, pcm in extract(root, batch):
                needed -= add(item, pcm, split)
    for name in ["provenance.json", "manifest.csv"]:
        temp = output / (name + ".tmp")
        with temp.open("w") as stream:
            if name.endswith(".json"):
                json.dump(records, stream, ensure_ascii=False)
            else:
                writer = csv.DictWriter(stream, fieldnames=FIELDS)
                writer.writeheader()
                writer.writerows(rows)
        temp.replace(output / name)
    return dict(Counter((r["split"], r["label"]) for r in rows))
