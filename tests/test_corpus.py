import csv
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import soundfile as sf

from modules.corpus.facade import build


class CorpusTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.out = self.root / "experiment"
        (self.root / "index").mkdir()
        (self.root / "ru").mkdir()
        self.shard("first", range(8))

    def shard(self, name, sources, language="ru", midpoint=1200, shift=0):
        (self.root / language).mkdir(exist_ok=True)
        rows = []
        with (self.root / "index" / f"{language}-{name}.jsonl").open("w") as stream:
            for source in sources:
                for i, category in enumerate(["core", "core", "near", "background", "background"]):
                    clip = f"{name}-{source}-{i}"
                    pcm = np.arange(40000, dtype=np.int16) + 10 * source + min(i, 3) + shift
                    audio = io.BytesIO()
                    sf.write(audio, pcm, 16000, format="FLAC")
                    event = ["target", "lemma", "core", midpoint - 100, midpoint + 100, "both" if i == 0 else "asr_only"]
                    index = dict(clip=clip, source=str(source), category=category, selected=i != 1,
                                 agreement=i == 0, start_ms=200, duration_ms=2500, rg=0, row=len(rows),
                                 pcm_sha256=hashlib.sha256(pcm).hexdigest(), similar=["near"],
                                 events=[event] if i < 2 else [])
                    rows.append(dict(clip_id=clip, audio={"bytes": audio.getvalue()},
                                     words=[dict(word="near", start=1.1, end=1.3)]))
                    print(json.dumps(index), file=stream)
        pq.write_table(pa.Table.from_pylist(rows), self.root / language / f"{name}.parquet")

    def run_build(self):
        build(self.root, self.out)
        with (self.out / "manifest.csv").open() as stream:
            return list(csv.DictReader(stream))

    def test_recording_balance_and_cap(self):
        for i in range(1, 10):
            self.shard(f"more{i}", range(3), shift=i * 100)
        rows = self.run_build()
        validation = [r for r in rows if r["split"] == "val"]
        counts = []
        for group in {r["group"] for r in validation}:
            labels = [r["label"] for r in validation if r["group"] == group]
            self.assertEqual(labels.count("0"), labels.count("1"))
            counts.append(labels.count("1"))
        self.assertEqual(max(counts), 8)

    def test_balanced_languages_and_edge_padding(self):
        self.shard("early", range(8, 12), "uk", 100)
        self.shard("late", range(12, 16), "uk", 2400)
        rows = self.run_build()
        records = json.loads((self.out / "provenance.json").read_text())
        for split in ("train", "val"):
            positives = [r for r in rows if r["split"] == split and r["label"] == "1"]
            self.assertEqual({records[r["id"]]["shard"][:2] for r in positives}, {"uk", "ru"})
        self.assertGreaterEqual(len({r["group"] for r in rows if r["split"] == "val"}), 6)
        for row in rows:
            record = records[row["id"]]
            if row["label"] != "1" or not record["shard"].startswith("uk"):
                continue
            pcm, _ = sf.read(self.out / row["path"], dtype="int16")
            early = record["clip"].startswith("early")
            original = np.arange(40000, dtype=np.int16) + 10 * int(row["group"]) + int(record["clip"][-1])
            self.assertEqual(pcm[12800], original[1600 if early else 38400])
            self.assertFalse(np.any(pcm[:11200] if early else pcm[-11200:]))

    def test_labels_and_provenance(self):
        rows = self.run_build()
        metadata = json.loads((self.out / "provenance.json").read_text())
        self.assertEqual({r["id"] for r in rows}, set(metadata))
        self.assertEqual({m["category"] for m in metadata.values()}, {"near", "core", "background"})
        for item in metadata.values():
            if item["event"]:
                if item["manifest"]["split"] == "val":
                    self.assertEqual(item["event"][-1], "both")
            else:
                self.assertTrue(item["selected"])
            self.assertEqual(item["source"], item["manifest"]["group"])

    def test_append_and_freeze(self):
        rows = self.run_build()
        val = [r for r in rows if r["split"] == "val"]
        groups = {r["group"] for r in val}
        self.assertGreaterEqual(len(groups), 3)
        self.assertEqual(len(val), 2 * len(groups))
        self.assertEqual(rows, self.run_build())
        self.shard("additional", range(12))
        more = self.run_build()
        self.assertEqual(more[:len(rows)], rows)
        self.assertGreater(len(more), len(rows))
        self.assertEqual([r for r in more if r["split"] == "val"], val)
        self.assertFalse(groups & {r["group"] for r in more if r["split"] == "train"})
        self.assertEqual(len({r["id"] for r in more}), len(more))
        self.assertEqual(sum(int(r["label"]) for r in more) * 2, len(more))
        first = next(r for r in val if r["label"] == "1")
        audio = self.out / first["path"]
        pcm, rate = sf.read(audio, dtype="int16")
        self.assertEqual((len(pcm), rate, pcm[0]), (25600, 16000, 6400 + 10 * int(first["group"])))
        self.assertEqual(first["id"], hashlib.sha256(pcm).hexdigest())
        sf.write(audio, np.zeros(25600), rate)
        with self.assertRaises(ValueError):
            self.run_build()


class SyncTest(unittest.TestCase):
    def test_pinned_shard_resume_and_index(self):
        from unittest.mock import MagicMock, patch

        from modules.corpus.facade import sync

        pcm = np.arange(16000, dtype=np.int16)
        audio = io.BytesIO()
        sf.write(audio, pcm, 16000, format="FLAC")
        table = pa.Table.from_pylist([
            dict(clip_id=str(i), recording_id="group", start=1.0, end=2.0, selected=True,
                 reference=ref, hypothesis=word, group="verified", audio={"bytes": audio.getvalue()},
                 words=[dict(word=word, start=0.1, end=0.3)])
            for i, (ref, word) in enumerate([("Бля!", "бля"), ("", "нахуй"), ("", "гребля"), ("", "небо")])
        ])
        data = io.BytesIO()
        pq.write_table(table, data, row_group_size=2)
        raw = data.getvalue()
        sha = "b918a4ff2ef8c56933a06e346f6294cb0f0c686e"
        digest = hashlib.sha256(raw).hexdigest()
        repo = MagicMock()
        repo.json.return_value = dict(sha=sha, siblings=[
            dict(rfilename=f"data/uk/yodas3.1-uk/{name}.parquet", size=len(raw), lfs={"sha256": digest})
            for name in ("a", "b")
        ])
        chunk = MagicMock()
        chunk.__enter__.return_value = chunk
        chunk.status_code = 206
        chunk.iter_content.return_value = [raw[11:]]
        with tempfile.TemporaryDirectory() as directory, patch("requests.get", side_effect=[repo, chunk, repo]) as get:
            root = Path(directory)
            (root / "uk").mkdir()
            (root / "uk/a.part").write_bytes(raw[:11])
            sync(root, shards=1)
            sync(root, shards=1)
            self.assertIn(sha, get.call_args_list[0].args[0])
            self.assertEqual(get.call_args_list[1].kwargs["headers"]["Range"], "bytes=11-")
            self.assertEqual((root / "uk/a.parquet").read_bytes(), raw)
            self.assertFalse((root / "uk/b.parquet").exists())
            rows = [json.loads(line) for line in (root / "index/uk-a.jsonl").read_text().splitlines()]
            self.assertEqual([r["category"] for r in rows], ["core", "core", "near", "background"])
            self.assertEqual(rows[0]["events"], [["бля", "блядь", "core", 100, 300, "both"]])
            self.assertEqual(rows[1]["events"][0][-1], "asr_only")
            self.assertEqual((rows[3]["rg"], rows[3]["row"]), (1, 1))
