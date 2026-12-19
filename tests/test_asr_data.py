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

from approaches.tinyasr_finetuned.prepare import main


def rows(directory, split):
    return [json.loads(line) for line in (directory / f"{split}.jsonl").read_text().splitlines()]


class PhraseTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "index").mkdir()
        (self.root / "manifest.csv").write_text("group,split\nfrozen,val\n")
        for lang, base in [("ru", 0), ("uk", 100)]:
            (self.root / lang).mkdir()
            records = []
            with (self.root / "index" / f"{lang}-a.jsonl").open("w") as index:
                for i in range(16):
                    source = "frozen" if i == 0 else f"{lang}{i // 2}"
                    text = "Ой, блять!" if i % 2 == 0 else "Ой!"
                    pcm = np.arange(40000, dtype=np.int16) + base + (0 if i == 2 else i)
                    audio = io.BytesIO()
                    sf.write(audio, pcm, 16000, format="FLAC")
                    records.append(dict(clip_id=str(i), recording_id=source, group="verified",
                                        selected=True, reference=text, hypothesis=text,
                                        audio={"bytes": audio.getvalue()}))
                    item = dict(clip=str(i), source=source, origin="verified", selected=True,
                                category="background" if i % 2 else "core", agreement=i % 2 == 0,
                                pcm_sha256=hashlib.sha256(pcm).hexdigest(), duration_ms=2500, rg=0, row=i)
                    print(json.dumps(item), file=index)
            pq.write_table(pa.Table.from_pylist(records), self.root / lang / "a.parquet")

    def prepare(self, name, parent=None):
        output = self.root / name
        args = ["--root", str(self.root), "--manifest", str(self.root / "manifest.csv"),
                "--output", str(output), "--limit", "4"]
        main(args + (["--parent", str(parent)] if parent else []))
        return output

    def test_full_phrases_and_fixed_holdouts(self):
        first = self.prepare("first")
        dev = rows(first, "dev")
        train = rows(first, "train")
        self.assertEqual(len(train), 4)
        self.assertEqual({(x["lang"], x["text"]) for x in train},
                         {(lang, text) for lang in ("uk", "ru") for text in ("Ой, блять!", "Ой!")})
        self.assertTrue(dev)
        self.assertFalse({x["group"] for x in train} & {x["group"] for x in dev})
        self.assertEqual(len({x["id"] for x in train + dev}), len(train + dev))
        for item in train + dev:
            self.assertNotEqual(item["group"], "frozen")
            pcm, rate = sf.read(first / item["audio"], dtype="int16")
            self.assertEqual((len(pcm), rate), (40000, 16000))
            self.assertNotIn(pcm[0], [0, 100])
            self.assertEqual(hashlib.sha256(pcm).hexdigest(), item["id"])

    def test_incremental_lineage(self):
        previous = None
        seen = set()
        for name in ("initial", "second", "third"):
            current = self.prepare(name, previous)
            ids = {row["id"] for row in rows(current, "train")}
            self.assertFalse(ids & seen)
            seen.update(ids)
            snapshot = json.loads((current / "snapshot.json").read_text())
            self.assertEqual(snapshot["train_ids"], sorted(seen))
            if previous:
                self.assertEqual(rows(current, "dev"), rows(previous, "dev"))
                self.assertEqual(snapshot["parent_sha256"],
                                 hashlib.sha256((previous / "snapshot.json").read_bytes()).hexdigest())
            previous = current
        (self.root / "manifest.csv").write_text("group,split\nfrozen,val\nextra,val\n")
        with self.assertRaisesRegex(ValueError, "manifest"):
            self.prepare("changed", previous)

    def test_stale_core_agreement_rejected_before_publish(self):
        path = self.root / "uk" / "a.parquet"
        records = pq.read_table(path).to_pylist()
        for row in records:
            row["hypothesis"] = "Ой!"
        pq.write_table(pa.Table.from_pylist(records), path)
        with self.assertRaisesRegex(ValueError, "transcript"):
            self.prepare("stale")
        self.assertFalse((self.root / "stale").exists())
