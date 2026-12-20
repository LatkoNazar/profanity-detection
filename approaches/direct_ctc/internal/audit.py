import json
from collections import Counter, defaultdict
from time import perf_counter

import numpy as np

from shared.tracking.facade import create_run
from .augmentation import verified_pcm
from .data import records
from .model import checksum, digest

ORDINARY = set("все вы ж за знает мать на налево ним ногу пошли пошёл с собачий твою театр тудей туди тудий".split())
SAMPLES = 128000
FRAMES = 198


def summarize(rows, dimensions, vocabulary):
    counts = Counter(r["id"] for r in rows)
    unique = {}
    for row in rows:
        if unique.setdefault(row["id"], row) != row:
            raise ValueError(f"conflicting rows for {row['id']}")
    rules = {key: dict(positive=0, background=0) for key in ("pcm", "frames")}
    distributions = {field: defaultdict(Counter) for field in ("origin", "source", "samples", "frames")}
    flags = dict(weak=[], unchecked=[], boundary=[], missing_edge=[], timing=[], mismatch=[])
    oov, ordinary = {}, {}
    for key, row in unique.items():
        words = row["words"]
        label = "positive" if words else "background"
        samples, frames = dimensions[row.get("pcm_sha256", key)]
        fields = dict(origin=row.get("origin", "007"), samples=str(samples), frames=str(frames),
                      source=row.get("source", row.get("profanity", {}).get("source", "unknown")))
        for field, value in fields.items():
            distributions[field][value][label] += 1
        rules["pcm"][label] += samples == SAMPLES
        rules["frames"][label] += frames == FRAMES
        checks = dict(weak=row["quality"] == "weak", unchecked=not row.get("audio_checked"),
                      boundary=words and (row.get("edge") not in (None, "missing", "contained")
                                          or row.get("edge_flags")),
                      missing_edge=words and row.get("edge", "missing") == "missing",
                      timing=row.get("timing_flags"),
                      mismatch=(samples == SAMPLES) != (frames == FRAMES))
        for flag, value in checks.items():
            if value:
                flags[flag].append(key)
        if set(words) - vocabulary:
            oov[key] = [w for w in words if w not in vocabulary]
        if len(words) > 1 and ORDINARY.intersection(words):
            ordinary[key] = [w for w in words if w in ORDINARY]
    return dict(entries=len(rows), unique=len(unique), rules=rules, distributions=distributions,
                repetitions={k: n for k, n in counts.items() if n > 1}, oov=oov, ordinary=ordinary,
                counts={k: len(v) for k, v in dict(flags, oov=oov, ordinary=ordinary).items()}, **flags)


def backgrounds(positive, dimensions, windows, used):
    groups = {}
    for key, row in positive.items():
        samples, _ = dimensions[row["audio"]["pcm_sha256"]]
        group = groups.setdefault(row["group"], {})
        bucket = group.setdefault(str(samples), dict(targets=[], candidate=[], verified=[]))
        bucket["targets"].append(key)
    for row in records(windows):
        audio, label = row["audio"], row["profanity"]
        samples = audio["end_frame"] - audio["start_frame"]
        bucket = groups.get(row["group"], {}).get(str(samples))
        if (bucket and row["id"] not in used and audio["rate"] == 16000
                and label["tier"] == "no_evidence" and not label["words"]):
            status = "verified" if row["audio_checked"] and row.get("gold") else "candidate"
            bucket[status].append(row["id"])
    return groups


def inspect_data(root, plans, validation, manifest):
    folder = plans[0].parent
    windows = manifest.with_name("windows.jsonl")
    files = [*plans, validation, manifest, windows, folder / "vocabulary.json", folder / "config.json"]
    hashes = {path.name: digest(path) for path in files}
    cache = folder.parent.parent / json.loads((folder / "config.json").read_text())["cache"]
    vocabulary = set(json.loads((folder / "vocabulary.json").read_text()))
    train = [row for plan in plans for row in json.loads(plan.read_text())["rows"]]
    control = json.loads(validation.read_text())
    positive = {r["id"]: r for r in records(manifest)}
    if set(positive) != {r["id"] for r in train if r["words"]}:
        raise ValueError("manifest and training targets differ")
    dimensions, features = {}, {}
    ids = defaultdict(set)
    for row in train + control:
        key = row["id"]
        pcm = row.get("pcm_sha256", key)
        if key in positive:
            source = positive[key]
            if (source["group"] != row["group"] or source["audio"]["pcm_sha256"] != pcm
                    or [w.casefold() for w in source["profanity"]["words"]] != row["words"]):
                raise ValueError(f"inconsistent manifest for {key}")
        ids[pcm].add(key)
        if pcm not in dimensions:
            path = cache / f"{pcm}.npy"
            features[pcm] = digest(path)
            dimensions[pcm] = (len(verified_pcm(root, row)), len(np.load(path)))
    hashes.update(features=checksum(features), pcm=checksum(sorted(ids)))
    overlap = {r["group"] for r in train}.intersection(r["group"] for r in control)
    shared = {r["id"] for r in train}.intersection(r["id"] for r in control)
    return dict(hashes=hashes, train=summarize(train, dimensions, vocabulary),
                validation=summarize(control, dimensions, vocabulary),
                overlap_groups=sorted(overlap), overlap_ids=sorted(shared),
                duplicate_pcm={k: sorted(v) for k, v in ids.items() if len(v) > 1},
                background=backgrounds(positive, dimensions, windows, {r["id"] for r in train + control}))


def run(root, folder):
    from ..facade import audit

    start = perf_counter()
    state = root / "runs/direct011"
    client, run_id = create_run(state, "direct-ctc", {"purpose": "e07"})
    try:
        epochs = json.loads((folder / "config.json").read_text())["epochs"]
        report = audit(root, plans=[folder / f"epoch-{i}.json" for i in range(epochs)],
                       validation=folder / "validation.json", manifest=root / "runs/dataset_v2/combined.jsonl")
        path = state / run_id / "results/report.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2))
        params = dict(samples=SAMPLES, frames=FRAMES, ordinary=sorted(ORDINARY), **report["hashes"])
        for key, value in params.items():
            client.log_param(run_id, key, value)
        for split in ("train", "validation"):
            data = report[split]
            for key, value in dict(unique=data["unique"], **data["counts"]).items():
                client.log_metric(run_id, f"{split}_{key}", value)
        client.log_artifacts(run_id, str(path.parent))
        seconds = perf_counter() - start
        client.log_metric(run_id, "total_seconds", seconds)
        client.set_terminated(run_id)
        return dict(run_id=run_id, report=str(path), seconds=seconds)
    except BaseException:
        client.set_terminated(run_id, status="FAILED")
        raise
