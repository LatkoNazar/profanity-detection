import hashlib
import json
import re
from collections import Counter

from .background import sample, signal
from .labels import EXTRA_SIGNALS, extract
from .snapshot import verify
from .sources import digest, index, records


V3_SUMMARY = "0d29e5f7662ee91354cf38d2e5e600c3c45b5400a9dbdec3b620ecb3603bf14c"
REVIEWS = "9f03bed861b9e829e1deba9c6b7e44239b2398c0dde4feece935f938330c35b3"
REASONS = {"keep", "core", "split", "spelling", "missing", "repeat", "remove", "uncertain", "exclude"}


def snapshot(config):
    root = config.root
    folder = root / "runs/dataset_v3"
    path = folder / "summary.json"
    summary_hash = digest(path)
    if config.frozen:
        verify(root)
        if summary_hash != V3_SUMMARY:
            raise ValueError("changed v3 snapshot")
    info = json.loads(path.read_bytes())
    hashes = {str(path.relative_to(root)): summary_hash, **info["input_sha256"]}
    for name, value in info["manifest_sha256"].items():
        hashes[f"runs/dataset_v3/{name}"] = value
    for name, value in hashes.items():
        if digest(root / name) != value:
            raise ValueError(f"changed input {name}")
    return folder, hashes


def decisions(config):
    paths = sorted(config.reviews.glob("*.jsonl"))
    files = {path.name: path.read_bytes() for path in paths}
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
    rows = index(json.loads(line) for data in files.values() for line in data.splitlines())
    checksum = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
    if config.frozen and checksum != REVIEWS:
        raise ValueError("changed review snapshot")
    return rows, hashes, checksum


def validate(row, decision):
    key = row["id"]
    words = decision.get("words")
    reason = decision.get("reason")
    if (decision.get("old") != row["profanity"]["words"] or not isinstance(reason, str) or reason not in REASONS
            or not isinstance(decision.get("uncertain"), bool)
            or reason == "keep" and words != [w.lower() for w in decision["old"]]
            or not all(isinstance(decision.get(k), str) and decision[k].strip() for k in ("note", "reviewer"))
            or not isinstance(words, list) or bool(words) == (reason == "exclude")
            or any(not isinstance(w, str) or w != w.casefold()
                   or not re.fullmatch(r"[^\W\d_]+(?:[-'’ʼ][^\W\d_]+)*", w) for w in words)):
        raise ValueError(f"invalid decision {key}")


def reviewed(row, decision, forms):
    words = decision["words"]
    reason = decision["reason"]
    observed = extract(row["stock"]["transcript"], forms)
    weak = decision["uncertain"] or reason == "uncertain" or not row["selected"] or observed != words
    return dict(row, words=words, review=decision, v3_words=row["words"], v3_selected=row["selected"],
                selected=bool(words), uncertain=weak, stock_words=observed)


def check_partition(folder, candidates):
    controls = index(records(folder / "controls.jsonl"))
    held = {r["group"] for r in controls.values()}
    ids, pcm = set(controls), set(controls)
    for row in candidates:
        key = row["audio"]["pcm_sha256"]
        if row["group"] in held or row["id"] in ids or key in pcm:
            raise ValueError(f"control or duplicate collision {row['id']}")
        ids.add(row["id"])
        pcm.add(key)


def pairing(rows, background):
    pairs = Counter()
    gaps = []
    for row in background:
        positive = rows[row["paired_with"]]
        pairs[f"{positive['origin']}/{row['origin']}"] += 1
        gaps.append(abs(positive["audio"]["frames"] - row["audio"]["frames"]))
    return dict(origins=pairs, exact=sum(gap == 0 for gap in gaps),
                within_second=sum(gap <= 16000 for gap in gaps), max_gap_frames=max(gaps, default=0))


def repair(config):
    folder, inputs = snapshot(config)
    rows = index(records(folder / "positives.jsonl"))
    reviews, hashes, checksum = decisions(config)
    if not rows or rows.keys() != reviews.keys():
        raise ValueError(f"review IDs missing={len(rows.keys()-reviews.keys())} extra={len(reviews.keys()-rows.keys())}")
    for key, row in rows.items():
        validate(row, reviews[key])
    forms = EXTRA_SIGNALS | {w for r in rows.values() for w in r["words"]}
    forms.update(w for d in reviews.values() for w in d["words"])
    audit = [reviewed(row, reviews[key], forms) for key, row in rows.items()]
    positives = [r for r in audit if r["selected"]]
    strict = [r for r in rows.values() if r["selected"]]
    excluded = [r for r in audit if not r["selected"]]
    pool = []
    for row in records(folder / "background.jsonl"):
        if row["reason"] == "eligible" and signal(row, forms) == "eligible":
            row.pop("paired_with", None)
            row["selected"] = False
            pool.append(row)
    check_partition(folder, audit + pool)
    other = sample(pool, positives, config.seed, nearest=True)
    background = [r for r in pool if r["selected"]]
    summary = dict(version="v3.1", frozen=config.frozen, seed=config.seed, input_sha256=inputs,
                   reviews_sha256=hashes, review_digest=checksum, other_group=other,
                   reasons=Counter(r["review"]["reason"] for r in audit),
                   pairs=pairing(rows, background), eligible=len(pool), accepted=len(positives),
                   changed=sum(r["review"]["old"] != r["words"] for r in positives),
                   stock_disagreements=sum(r["stock_words"] != r["words"] for r in positives),
                   uncertain=sum(r["uncertain"] for r in positives))
    return dict(positives=audit, strict=strict, excluded=excluded, train=positives + background), summary
