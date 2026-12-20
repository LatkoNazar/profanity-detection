import csv
import hashlib
import io
import json
import re
import sys

import numpy as np
import pyarrow.parquet as pq
import soundfile as sf


def records(path):
    with path.open() as file:
        yield from map(json.loads, file)


def protected(experiment):
    held = list(records(experiment / "research01-full/dev.jsonl"))
    for folder in (experiment, experiment / "balanced"):
        with (folder / "manifest.csv").open() as file:
            held.extend(r for r in csv.DictReader(file) if r["split"] in ("dev", "val"))
    return {r["group"] for r in held}, {r["id"] for r in held}


def normalized(text):
    return " ".join((text or "").casefold().split())


def agreed(row, labels):
    forms = {normalized(item["word"]) for item in labels
             if item["category"] == "core" and not item.get("issue")}
    if not forms or "" in forms:
        return []
    pattern = r"(?<!\w)(?:" + "|".join(map(re.escape, sorted(forms, key=len, reverse=True))) + r")(?!\w)"
    ref, hyp = (re.findall(pattern, normalized(row[key])) for key in ("ref", "asr"))
    return " ".join(ref).split() if ref == hyp and set(ref) == forms else []


def reviewed_rows(root):
    luna = root / "runs/luna02"
    reviews = {}
    for path in ("findings.jsonl", "missed/results.jsonl"):
        for review in records(luna / path):
            if review["n"] in reviews:
                raise ValueError(f"duplicate review {review['id']}")
            reviews[review["n"]] = review
    for row in records(luna / "input/source.jsonl"):
        key = row["id"]
        review = reviews.pop(row["n"], None)
        if review and any(review[k] != row[k] for k in ("id", "clip", "group", "ref", "asr")):
            raise ValueError(f"{key} inconsistent review")
        yield row, review
    if reviews:
        raise ValueError(f"missing source for {next(iter(reviews.values()))['id']}")


def select(root):
    groups, excluded = protected(root / "data/experiment")
    seen = set()
    positives, background = [], []
    for row, review in reviewed_rows(root):
        key = row["id"]
        if key in seen:
            print(f"{key} duplicate PCM excluded", file=sys.stderr)
        if key in seen or row["split"] != "pool":
            excluded.add(key)
        seen.add(key)
        if row["group"] in groups or key in excluded:
            continue
        if review:
            if review["status"] == "candidate":
                words = agreed(row, review.get("astra") or review.get("review", []))
                if words:
                    positives.append(dict(row, words=words, audio_checked=review["audio_checked"]))
        elif row["old"] == "background" and normalized(row["ref"]) and normalized(row["asr"]):
            background.append(dict(row, words=[], audio_checked=False))
    rows = []
    for pool in positives, background:
        eligible = [r for r in pool if r["id"] not in excluded]
        eligible.sort(key=lambda r: (len(set(r["words"])) == len(r["words"]), r["id"]))
        if len(eligible) < 16:
            raise ValueError("need 16 agreed core and 16 background examples")
        rows.extend(eligible[:16])
    return rows


def read_group(root, shard, rg):
    return pq.ParquetFile(root / shard).read_row_group(
        rg, columns=["audio", "clip_id", "recording_id", "reference", "hypothesis"])


def read_pcm(root, row, table=None):
    if table is None:
        table = read_group(root, row["shard"], row["rg"])
    item = table.slice(row["row"], 1).to_pylist()[0]
    pcm, rate = sf.read(io.BytesIO(item["audio"]["bytes"]), dtype="int16")
    if (rate != 16000 or pcm.ndim != 1 or not pcm.size
            or hashlib.sha256(pcm.astype("<i2")).hexdigest() != row["id"]
            or item["clip_id"] != row["clip"] or item["recording_id"] != row["group"]
            or item["reference"] != row["ref"] or item["hypothesis"] != row["asr"]):
        raise ValueError(f"{row['id']} inconsistent PCM or source")
    return pcm.astype("float32") / 32768


def prepare(root, output):
    output.mkdir(parents=True, exist_ok=True)
    plan = []
    for row in select(root):
        audio = read_pcm(root, row)
        np.save(output / row["id"], audio)
        plan.append(dict(id=row["id"], group=row["group"], clip=row["clip"], lang=row["lang"],
                         samples=len(audio), words=row["words"], audio_checked=row["audio_checked"],
                         source="agreed_core" if row["words"] else "background"))
    (output / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2))
    return plan
