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


def add_background(root):
    plans = root / "runs/direct015/9f46bd1bb1704b56838c1ffe01b198a5/results"
    plans.mkdir(parents=True, exist_ok=True)
    rows, table = [], []
    for i, text in enumerate(("треба говорити", "а хулі ти мене")):
        pcm = np.arange(16000, dtype="<i2") + i + 5
        buf = io.BytesIO()
        sf.write(buf, pcm, 16000, format="FLAC")
        rows.append(dict(n=i, id=hashlib.sha256(pcm).hexdigest(), group="train",
                         clip=str(i), shard="test.parquet", rg=0, row=i, ref=text, asr=text,
                         old="background", source="background", split="pool", words=[],
                         quality="negative", variant="original"))
        table.append(dict(audio={"bytes": buf.getvalue()}, clip_id=str(i), recording_id="train",
                          reference=text, hypothesis=text))
    pq.write_table(pa.Table.from_pylist(table), root / "test.parquet")
    for epoch in range(5):
        (plans / f"epoch-{epoch}.json").write_text(json.dumps({"rows": rows if not epoch else []}))
    (root / "runs/dataset_v2/sources.json").write_text("{}")
    folder = root / "data/corpus/discovery02"
    (folder / "clips").mkdir(parents=True, exist_ok=True)
    pcm = np.arange(32000, dtype="<i2")
    key = hashlib.sha256(pcm).hexdigest()
    path = f"clips/{key}.flac"
    sf.write(folder / path, pcm, 16000)
    sf.write(folder / "source.flac", pcm, 16000)
    source = dict(recording_id="independent", flac="source.flac",
                  flac_sha256=hashlib.sha256((folder / "source.flac").read_bytes()).hexdigest())
    (folder / "manifest.jsonl").write_text(json.dumps(source))
    (folder / "asr.jsonl").write_text(json.dumps(dict(id=key, path=path, group="independent",
                                                      offset_samples=0, status="unreviewed")))


class TestBackground(unittest.TestCase):
    def test_suspect_form_cannot_be_background(self):
        from shared.dataset.facade import build
        from tests.test_dataset_v3 import prepare

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config = prepare(root)
            add_background(root)
            build(config)
            output = root / "runs/dataset_v3"
            rows = list(map(json.loads, (output / "background.jsonl").read_text().splitlines()))
            self.assertEqual([r["ref"] for r in rows if r["selected"]], ["треба говорити"])
            self.assertEqual(next(r["reason"] for r in rows if not r["selected"]), "target_signal")
            self.assertEqual(json.loads((output / "discovery.jsonl").read_text())["status"], "unreviewed")

    def test_discovery_rejects_source_mismatch_and_legacy_groups(self):
        from shared.dataset.facade import build
        from tests.test_dataset_v3 import prepare

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config = prepare(root)
            add_background(root)
            manifest = root / "data/corpus/discovery02/manifest.jsonl"
            original = manifest.read_text()
            manifest.write_text(original.replace("independent", "control"))
            with self.assertRaisesRegex(ValueError, "discovery group collision"):
                build(config)
            manifest.write_text(original)
            path = next((manifest.parent / "clips").glob("*.flac"))
            sf.write(path, np.arange(32000, dtype="<i2") + 1, 16000)
            with self.assertRaisesRegex(ValueError, "invalid PCM"):
                build(config)
            self.assertFalse((root / "runs/dataset_v3").exists())

    def test_window_with_overlap_stays_out_of_train(self):
        from shared.dataset.facade import build
        from tests.test_dataset_v3 import prepare

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config = prepare(root)
            add_background(root)
            path = root / "audio.flac"
            sf.write(path, np.arange(256000, dtype="<i2"), 16000)
            sources = dict(vid=dict(path=path.name, frames=256000,
                                    sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
            base = root / "runs/dataset_v2"
            (base / "sources.json").write_text(json.dumps(sources))
            windows = []
            for lo, risks in [(0, []), (128000, ["audio_overlap"])]:
                info = dict(path=path.name, start_frame=lo, end_frame=lo + 128000, rate=16000)
                signals = dict(tier="no_evidence", risks=risks, pending=False, review=None,
                               evidence=[], words=[], luna=dict(masked=False, proposals=[], quarantine=[]))
                windows.append(dict(id=f"yt:vid:{lo}:{lo + 128000}", group="yt:vid", video_id="vid",
                                    audio=info, training_allowed=False, processed=True, profanity=signals,
                                    ref="ясна погода", asr="ясна погода", flags=[], timing_flags=[]))
            (base / "windows.jsonl").write_text("\n".join(map(json.dumps, windows)))
            build(config)
            path = root / "runs/dataset_v3/background.jsonl"
            rows = [r for r in map(json.loads, path.read_text().splitlines()) if r["group"] == "yt:vid"]
            self.assertEqual([r["reason"] for r in rows], ["eligible", "uncertain_window"])
            self.assertFalse(rows[1]["selected"])
            self.assertFalse(rows[0]["training_allowed"])
            self.assertEqual(rows[0]["audio"]["frames"], 128000)
