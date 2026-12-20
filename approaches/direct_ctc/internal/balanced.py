import csv
import json
import random
import re
from collections import defaultdict

from .model import checksum
from .data import normalized, protected, records, reviewed_rows


def label(row, review):
    if not review:
        if row["old"] == "background" and normalized(row["ref"]) and normalized(row["asr"]):
            return dict(words=[], source="background", quality="negative", audio_checked=False)
        return
    if review["status"] != "candidate":
        return
    labels = review.get("astra") or review.get("review", [])
    forms = {normalized(item["word"]) for item in labels
             if item["category"] == "core" and not item.get("issue")}
    if not forms:
        return
    pattern = r"(?<!\w)(?:" + "|".join(map(re.escape, sorted(forms, key=len, reverse=True))) + r")(?!\w)"
    matches = {key: re.findall(pattern, normalized(row[key])) for key in ("asr", "ref")}
    source = max(matches, key=lambda k: len(set(matches[k])))
    chosen = matches[source]
    if not chosen or "" in forms:
        raise ValueError(f"{row['id']} no literal core match")
    omitted = sorted(forms.difference(chosen))
    agreed = matches["ref"] == matches["asr"] and not omitted
    return dict(words=" ".join(chosen).split(), source=source, matches=matches, omitted=omitted,
                quality="agreed" if agreed else "weak", audio_checked=review["audio_checked"])


def stratified(rows, size):
    groups = defaultdict(list)
    for row in sorted(rows, key=lambda r: r["id"]):
        groups[row["group"]].append(row)
    result = []
    while len(result) < size and any(groups.values()):
        result.extend(g.pop() for g in groups.values() if g)
    if len(result) < size:
        raise ValueError(f"need {size} held-out examples, found {len(result)}")
    return result[:size]


def dataset(root):
    experiment = root / "data/experiment"
    groups, excluded = protected(experiment)
    legacy = {r["group"] for r in records(experiment / "research01-full/dev.jsonl")}
    for folder in (experiment, experiment / "balanced"):
        provenance = json.loads((folder / "provenance.json").read_text())
        with (folder / "manifest.csv").open() as file:
            for r in csv.DictReader(file):
                if r["split"] in ("val", "dev"):
                    excluded.add(provenance[r["id"]]["pcm_sha256"])
                    if folder == experiment:
                        legacy.add(r["group"])
    validation_groups = groups - legacy
    train = {"positive": [], "negative": []}
    held = defaultdict(list)
    seen, duplicates = set(), set()
    for row, review in reviewed_rows(root):
        key = row["id"]
        if key in seen:
            duplicates.add(key)
        seen.add(key)
        validation = row["split"] == "val" and row["group"] in validation_groups
        if not validation and (row["split"] != "pool" or row["group"] in groups or key in excluded):
            continue
        if target := label(row, review):
            pool = held[target["quality"]] if validation else train["positive" if target["words"] else "negative"]
            pool.append(dict(row, **target))
    for pool in (*train.values(), *held.values()):
        pool[:] = [r for r in pool if r["id"] not in duplicates]
    validation = stratified(held["agreed"], 16) + stratified(held["weak"], 16) + stratified(held["negative"], 32)
    return dict(train, validation=validation, duplicate_pcm_excluded=sorted(duplicates))


def plan_epoch(dataset, *, seed, epoch, recipe="original"):
    if recipe != "original" and not (recipe == "e05" and dataset.get("version") == "v2"):
        raise ValueError("unknown recipe")
    positives, pool = dataset["positive"], dataset["negative"]
    count = len(positives)
    if not count or count > len(pool):
        raise ValueError("need positives and at least as many unique negatives")
    positive_ids = {r["id"] for r in positives}
    negative_ids = {r["id"] for r in pool}
    if len(positive_ids) != count or len(negative_ids) != len(pool) or positive_ids & negative_ids:
        raise ValueError("duplicate training PCM")
    if epoch < 0:
        raise ValueError("epoch must be nonnegative")
    rng = random.Random(seed)
    order = list(range(len(pool)))
    rng.shuffle(order)
    cursor = 0
    for _ in range(epoch + 1):
        indices = order[cursor:cursor + count]
        cursor += count
        if cursor > len(pool):
            cursor -= len(pool)
            used = set(indices)
            rng.shuffle(order)
            prefix = [i for i in order if i not in used][:cursor]
            taken = set(prefix)
            order = prefix + [i for i in order if i not in taken]
            indices.extend(order[:cursor])
    rows = positives + [pool[i] for i in indices]
    random.Random(f"{seed}:{epoch}").shuffle(rows)
    if recipe == "e05":
        from .augmentation import assign

        rows = assign(rows, positives, seed, epoch)
    elif dataset.get("version") == "v2":
        rows = [dict(r, variant=recipe) for r in rows]
    return dict(epoch=epoch, seed=seed, rows=rows, sha256=checksum(rows))
