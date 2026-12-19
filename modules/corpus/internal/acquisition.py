import hashlib
import io
import json
from pathlib import Path
import re
import time

import pyarrow.parquet as pq
import requests
import soundfile as sf

from .terms import annotate


DATASET = "speech-uk/yodas-tinyasr-50h"
REVISION = "b918a4ff2ef8c56933a06e346f6294cb0f0c686e"
COLUMNS = ["clip_id", "recording_id", "start", "selected", "reference", "hypothesis", "audio", "words", "group"]


def download(item, dest):
    expected = item["lfs"]["sha256"]
    size = item["size"]
    url = f"https://huggingface.co/datasets/{DATASET}/resolve/{REVISION}/{item['rfilename']}"
    temp = dest.with_suffix(".part")
    if dest.exists():
        with dest.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError(f"Invalid cached shard: {dest}")
        return
    for attempt in range(5):
        try:
            offset = temp.stat().st_size if temp.exists() else 0
            if offset < size:
                headers = {"Range": f"bytes={offset}-"} if offset else {}
                with requests.get(url, headers=headers, stream=True, timeout=60) as response:
                    response.raise_for_status()
                    mode = "ab" if response.status_code == 206 and offset else "wb"
                    with temp.open(mode) as stream:
                        for block in response.iter_content(524288):
                            stream.write(block)
            with temp.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() == expected:
                    temp.replace(dest)
                    return
            if temp.stat().st_size >= size:
                temp.unlink()
            raise ValueError(f"Incomplete or corrupt shard: {dest}")
        except (requests.RequestException, ValueError):
            if attempt == 4:
                raise
            time.sleep(2**attempt)


def describe(row, rg, number):
    with sf.SoundFile(io.BytesIO(row["audio"]["bytes"])) as audio:
        if audio.samplerate != 16000 or audio.channels != 1 or audio.format != "FLAC":
            raise ValueError(f"Unexpected audio format: {row['clip_id']}")
        pcm = audio.read(dtype="int16")
        if not len(pcm) or len(pcm) != audio.frames:
            raise ValueError(f"Truncated clip: {row['clip_id']}")
    return dict(clip=row["clip_id"], source=row["recording_id"], start_ms=round(row["start"] * 1000),
                duration_ms=round(len(pcm) / 16), pcm_sha256=hashlib.sha256(pcm.astype("<i2", copy=False)).hexdigest(),
                rg=rg, row=number, selected=row["selected"], origin=row["group"], **annotate(row))


def index(shard, dest):
    if dest.exists():
        return
    temp = dest.with_suffix(".tmp")
    with pq.ParquetFile(shard) as file, temp.open("w", encoding="utf-8") as stream:
        for rg in range(file.num_row_groups):
            rows = file.read_row_group(rg, columns=COLUMNS).to_pylist()
            for number, row in enumerate(rows):
                print(json.dumps(describe(row, rg, number), ensure_ascii=False), file=stream)
    temp.replace(dest)


def acquire(root: Path, shards=None):
    if shards is not None and shards < 1:
        raise ValueError("shards must be positive")
    url = f"https://huggingface.co/api/datasets/{DATASET}/revision/{REVISION}"
    response = requests.get(url, params={"blobs": "true"}, timeout=60)
    response.raise_for_status()
    repo = response.json()
    if repo["sha"] != REVISION:
        raise ValueError("Unexpected dataset revision")
    files = [x for x in repo["siblings"] if re.fullmatch(r"data/(uk|ru)/[^/]+/[a-z0-9]+\.parquet", x["rfilename"])]
    if not files:
        raise ValueError("Missing Ukrainian and Russian shards")
    (root / "index").mkdir(exist_ok=True, parents=True)
    for item in sorted(files, key=lambda x: (x["size"], x["rfilename"]))[:shards]:
        remote = Path(item["rfilename"])
        language = remote.parts[1]
        shard = root / language / remote.name
        shard.parent.mkdir(exist_ok=True)
        download(item, shard)
        index(shard, root / "index" / f"{language}-{shard.stem}.jsonl")
        print(shard, flush=True)
