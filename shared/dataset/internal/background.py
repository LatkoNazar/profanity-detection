import hashlib
import io
import json
import re
from collections import Counter, defaultdict

import numpy as np
import pyarrow.parquet as pq
import soundfile as sf

from .sources import digest, records


SUSPECT = re.compile(
    r"^(?:на|за|о|по|от|ви|вы|до|про|при|в|раз|роз|у|з|під|под|об|не|ни|ні)?"
    r"(?:хул[іи]$|ху[йяєёеюїи]|п[иі]зд|бля(?:$|д|т|ха)|[еєёї]ба|[еёї]б[уыіи]|[её]бн|єб|ёб|йоб)"
)


def audio(pcm, rate, expected=None, **source):
    key = hashlib.sha256(pcm.astype("<i2")).hexdigest()
    if rate != 16000 or pcm.ndim != 1 or not pcm.size or expected and expected != key:
        raise ValueError(f"invalid PCM {key}")
    return dict(source, rate=rate, frames=len(pcm), pcm_sha256=key)


def signal(row, forms):
    for channel in ("ref", "asr"):
        tokens = re.findall(r"\w+", (row[channel] or "").casefold())
        if not tokens:
            return "missing_text"
        if forms.intersection(tokens) or any(SUSPECT.search(t) for t in tokens):
            return "target_signal"
        if re.search(r"\*|__|\[.+?\]", row[channel]):
            return "masked_text"
    return "eligible"


def historical(root, hashes, forms):
    plans = root / "runs/direct015/9f46bd1bb1704b56838c1ffe01b198a5/results"
    groups = defaultdict(lambda: defaultdict(list))
    for epoch in range(5):
        path = plans / f"epoch-{epoch}.json"
        hashes[str(path.relative_to(root))] = digest(path)
        for row in json.loads(path.read_bytes())["rows"]:
            if not row["words"] or row.get("source") == "background":
                groups[row["shard"]][row["rg"]].append(row)
    for shard, blocks in sorted(groups.items()):
        with pq.ParquetFile(root / shard) as file:
            for rg, rows in sorted(blocks.items()):
                table = file.read_row_group(rg, columns=[
                    "audio", "recording_id", "clip_id", "reference", "hypothesis"])
                for row in rows:
                    item = table.slice(row["row"], 1).to_pylist()[0]
                    if (item["recording_id"], item["clip_id"], item["reference"], item["hypothesis"]) != (
                            row["group"], row["clip"], row["ref"], row["asr"]):
                        raise ValueError(f"inconsistent background source {row['id']}")
                    pcm, rate = sf.read(io.BytesIO(item["audio"]["bytes"]), dtype="int16")
                    info = audio(pcm, rate, row["id"], shard=shard, rg=rg, row=row["row"])
                    reason = signal(row, forms)
                    if (row["words"] or row["old"] != "background" or row["source"] != "background"
                            or row["quality"] != "negative" or row["split"] != "pool"
                            or row["variant"] != "original"):
                        reason = "conflicting_label"
                    if not pcm.any():
                        reason = "silence"
                    yield dict(row, audio=info, origin="E11", reason=reason,
                               training_allowed=False, selected=False)


def windows_from_source(root, windows, hashes, forms):
    path = root / "runs/dataset_v2/sources.json"
    hashes[str(path.relative_to(root))] = digest(path)
    sources = json.loads(path.read_bytes())
    videos = defaultdict(list)
    for row in windows:
        videos[row["video_id"]].append(row)
    for video, rows in sorted(videos.items()):
        source = sources[video]
        path = root / source["path"]
        hashes[source["path"]] = digest(path)
        if hashes[source["path"]] != source["sha256"]:
            raise ValueError(f"invalid source hash {path}")
        with sf.SoundFile(path) as file:
            if file.frames != source["frames"] or file.samplerate != 16000 or file.channels != 1:
                raise ValueError(f"invalid source audio {path}")
            end = 0
            for row in sorted(rows, key=lambda r: r["audio"]["start_frame"]):
                a = row["audio"]
                lo, hi = a["start_frame"], a["end_frame"]
                if (lo < end or hi <= lo or a["path"] != source["path"]
                        or row["group"] != f"yt:{video}" or a["rate"] != 16000
                        or row["id"] != f"yt:{video}:{lo}:{hi}"):
                    raise ValueError(f"overlap or invalid source {row['id']}")
                end = hi
                p = row["profanity"]
                if p["tier"] != "no_evidence":
                    continue
                reason = signal(row, forms)
                if (p["risks"] or p["pending"] or p["review"] or p["evidence"] or p["words"]
                        or p["luna"]["masked"] or p["luna"]["proposals"] or p["luna"]["quarantine"]
                        or not row["processed"] or row.get("overlap")
                        or (set(row["flags"]) | set(row["timing_flags"])) - {"corrected_chunk"}
                        or hi - lo != 128000 or hi > file.frames):
                    reason = "uncertain_window"
                if reason == "eligible":
                    file.seek(lo)
                    pcm = file.read(hi - lo, dtype="int16")
                    if len(pcm) != hi - lo:
                        raise ValueError(f"incomplete window {row['id']}")
                    a = dict(a, **audio(pcm, file.samplerate))
                    if not pcm.any():
                        reason = "silence"
                yield dict(row, audio=a, origin="transcribe18", reason=reason, words=[], selected=False)


def discovery(root, groups, reserved, hashes):
    folder = root / "data/corpus/discovery02"
    for name in ("manifest.jsonl", "asr.jsonl"):
        hashes[str((folder / name).relative_to(root))] = digest(folder / name)
    for row in records(root / "runs/luna02/input/source.jsonl"):
        groups.add(row["group"])
        reserved.add(row["id"])
    clips = defaultdict(list)
    for row in records(folder / "asr.jsonl"):
        clips[row["group"]].append(row)
    queue = []
    for source in records(folder / "manifest.jsonl"):
        group = source["recording_id"]
        if group in groups:
            raise ValueError(f"discovery group collision {group}")
        groups.add(group)
        path = folder / source["flac"]
        key = str(path.relative_to(root))
        hashes[key] = digest(path)
        if hashes[key] != source["flac_sha256"]:
            raise ValueError(f"discovery source mismatch {group}")
        with sf.SoundFile(path) as file:
            for row in clips.pop(group, []):
                if row["id"] in reserved or row["status"] != "unreviewed":
                    raise ValueError(f"discovery duplicate or status {row['id']}")
                reserved.add(row["id"])
                clip = folder / row["path"]
                pcm, rate = sf.read(clip, dtype="int16")
                info = audio(pcm, rate, row["id"], path=str(clip.relative_to(root)))
                file.seek(row["offset_samples"])
                if (file.samplerate != rate or len(pcm) != 32000 or not pcm.any()
                        or not np.array_equal(pcm, file.read(len(pcm), dtype="int16"))):
                    raise ValueError(f"discovery source PCM mismatch {row['id']}")
                queue.append(dict(row, audio=info, source_path=key, training_allowed=False,
                                  license=source.get("license"), source=source.get("source")))
    if clips:
        raise ValueError("missing discovery recording")
    return queue


def sample(rows, positives, seed, *, nearest=False):
    def rank(row):
        return hashlib.sha256(f"{seed}:{row['id']}".encode()).digest()

    pools = defaultdict(list)
    for row in sorted(rows, key=rank):
        if row["reason"] == "eligible":
            pools[row["group"]].append(row)
    taken = Counter()
    missing = []

    def select(group, positive):
        target = positive["audio"]["frames"]
        options = pools[group]
        best = min(range(len(options)), key=lambda i: abs(options[i]["audio"]["frames"] - target))
        options.pop(best).update(selected=True, paired_with=positive["id"])
        taken[group] += 1
        if not options:
            del pools[group]

    for positive in sorted(positives, key=rank):
        if positive["group"] in pools:
            select(positive["group"], positive)
        else:
            missing.append(positive)
    for positive in missing:
        if not pools:
            raise ValueError("insufficient screened background")
        target = positive["audio"]["frames"]
        origin = "transcribe18" if positive["origin"] == "v2" else "E11"
        if nearest:
            group = min(pools, key=lambda g: (pools[g][0]["origin"] != origin,
                                              min(abs(r["audio"]["frames"] - target) for r in pools[g]),
                                              taken[g]))
        else:
            group = min(pools, key=lambda g: (pools[g][0]["origin"] != origin,
                                              abs(pools[g][0]["audio"]["frames"] - target) > 16000,
                                              taken[g]))
        select(group, positive)
    return len(missing)


def screen(root, windows, positives, held_groups, reserved_pcm, forms, seed):
    hashes = {}
    rows = list(historical(root, hashes, forms))
    count = len(rows)
    rows.extend(windows_from_source(root, windows, hashes, forms))
    groups = held_groups | {row["group"] for row in positives}
    reserved = reserved_pcm | {row["audio"]["pcm_sha256"] for row in positives}
    for row in rows:
        if row["group"] in held_groups:
            raise ValueError(f"held background group {row['group']}")
        groups.add(row["group"])
        key = row["audio"].get("pcm_sha256")
        if key:
            if key in reserved:
                raise ValueError(f"background PCM collision {key}")
            reserved.add(key)
    missing = sample(rows, positives, seed)
    queue = discovery(root, groups, reserved, hashes)
    coverage = {
        stage: {key: Counter(r[key] for r in items) for key in ("origin", "group")}
        for stage, items in (("candidates", rows), ("eligible", [r for r in rows if r["reason"] == "eligible"]),
                             ("selected", [r for r in rows if r["selected"]]))
    }
    return rows, queue, dict(coverage=coverage, input_sha256=hashes, historical=count, windows=len(rows) - count,
                             reasons=Counter(row["reason"] for row in rows),
                             by_origin={origin: Counter(r["reason"] for r in rows if r["origin"] == origin)
                                        for origin in ("E11", "transcribe18")},
                             other_source=missing, discovery_groups=len({r["group"] for r in queue}))
