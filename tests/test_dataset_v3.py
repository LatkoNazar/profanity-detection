import csv
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

from tests.test_v3_background import add_background
from shared.dataset.facade import BuildConfig, build


def save(root, path, value):
    path = root / "runs" / path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value if isinstance(value, str) else json.dumps(value))


def prepare(root):
    pcm = np.arange(16000, dtype="<i2") + 10
    key = hashlib.sha256(pcm).hexdigest()
    audio = dict(path=f"runs/direct007/pcm/{key}.npy", frames=16000, rate=16000, pcm_sha256=key)
    (root / audio["path"]).parent.mkdir(parents=True)
    np.save(root / audio["path"], pcm.astype("float32") / 32768)
    words = ["хуй", "знает"]
    original = dict(id=key, group="train", n=1, lang="ru", split="pool", source="ref",
                    words=words, matches={"ref": ["хуй знает"], "asr": []},
                    ref="Хуй знает!", asr="", omitted=[], quality="weak")
    row = dict(id=key, group="train", origin="007", split="pool", training_allowed=False,
               audio=audio, original=original, profanity=dict(words=words, quality="weak", source="ref"))
    data = json.dumps(row) + "\n"
    save(root, "dataset_v2/combined.jsonl", data)
    save(root, "dataset_v2/windows.jsonl", "")
    save(root, "edge_probe/windows.jsonl", "")
    save(root, "luna02/input/source.jsonl", "")
    for split, path in [("control", "direct007/validation.json"), ("dev", "direct018/dev/manifest.json")]:
        save(root, path, [dict(id=hashlib.sha256(split.encode()).hexdigest(), group=split,
                               n=2, words=[], ref="hello", asr="hello", source="background")])
    files = ["tinyasr.wasm", "silero_vad.onnx.gz", "en-ru-uk.tzf.gz"]
    for name in files:
        save(root, "tinyasr/" + name, "test")
    runtime = dict(model="TinyASR en-ru-uk", revision="test", beam=1,
                   assets_sha256={"runs/tinyasr/" + name: hashlib.sha256(b"test").hexdigest() for name in files},
                   input_sha256=hashlib.sha256(data.encode()).hexdigest())
    save(root, "label_audit_019/stock.jsonl", dict(id=key, group="train", origin="007",
         n=1, words=words, lang="ru", source="ref", quality="weak", frames=16000,
         rate=16000, pcm_sha256=key, runtime=runtime, transcript="Ну, ХУЙ знает."))
    (root / "runs/label_audit_018").mkdir()
    with (root / "runs/label_audit_018/phrases.csv").open("w") as out:
        writer = csv.writer(out)
        writer.writerow(["split", "id", "source_n", "source", "expression", "words_json", "matches_json", "source_text"])
        writer.writerow(["train", key, 1, "ref", "хуй знает", json.dumps(words), json.dumps(["хуй знает"]), "Хуй знает!"])
    return BuildConfig(root)


class DatasetTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = prepare(self.root)
        add_background(self.root)

    def test_phrase_preserves_source(self):
        report = build(self.config)
        row = json.loads(report.output.joinpath("positives.jsonl").read_text())
        self.assertEqual(["хуй"], row["words"])
        self.assertEqual(["хуй", "знает"], row["original"]["words"])
        self.assertTrue(row["selected"])

    def test_reproducible_cli_and_immutable_inputs(self):
        paths = [p for p in self.root.rglob("*") if p.is_file()]
        before = [p.read_bytes() for p in paths]
        report = build(self.config)
        second = self.root / "second"
        subprocess.run([sys.executable, "-m", "shared.dataset", "--root", str(self.root),
                        "--output", str(second)], check=True, capture_output=True)
        for path in report.output.iterdir():
            self.assertEqual(path.read_bytes(), (second / path.name).read_bytes())
        self.assertEqual(before, [p.read_bytes() for p in paths])
        with self.assertRaises(FileExistsError):
            build(self.config)

    def test_pcm_corruption_stops_publication(self):
        path = next((self.root / "runs/direct007/pcm").glob("*.npy"))
        np.save(path, -np.load(path))
        with self.assertRaisesRegex(ValueError, "PCM"):
            build(self.config)
        self.assertFalse((self.root / "runs/dataset_v3").exists())

    def test_duplicate_input_fails(self):
        path = self.root / "runs/dataset_v2/combined.jsonl"
        path.write_text(path.read_text() * 2)
        with self.assertRaisesRegex(ValueError, "duplicate ID"):
            build(self.config)

    def test_protected_group_and_pcm(self):
        path = self.root / "runs/direct007/validation.json"
        protected = json.loads(path.read_text())[0]
        train = json.loads((self.root / "runs/dataset_v2/combined.jsonl").read_text())
        for field in ("group", "id"):
            path.write_text(json.dumps([{**protected, field: train[field]}]))
            with self.assertRaisesRegex(ValueError, "held"):
                build(self.config)

    def test_stock_is_bound_to_audio(self):
        path = self.root / "runs/label_audit_019/stock.jsonl"
        row = json.loads(path.read_text())
        path.write_text(json.dumps(dict(row, pcm_sha256="bad")))
        with self.assertRaisesRegex(ValueError, "stock linkage"):
            build(self.config)

    def test_surplus_repetition_reaches_review_only(self):
        path = self.root / "runs/label_audit_019/stock.jsonl"
        row = json.loads(path.read_text())
        path.write_text(json.dumps(dict(row, transcript="хуй, хуй знает")))
        report = build(self.config)
        self.assertEqual(0, report.counts["train"])
        result = json.loads(report.manifests["review"].read_text())
        self.assertEqual(["multiplicity"], result["reasons"])
        self.assertEqual("sequence_dispute", result["tier"])

    def test_competing_form_in_other_channel(self):
        path = self.root / "runs/dataset_v2/combined.jsonl"
        row = json.loads(path.read_text())
        row["original"]["asr"] = "ахуеть"
        path.write_text(json.dumps(row))
        path = self.root / "runs/label_audit_019/stock.jsonl"
        stock = json.loads(path.read_text())
        stock["runtime"]["input_sha256"] = hashlib.sha256(json.dumps(row).encode()).hexdigest()
        path.write_text(json.dumps(stock))
        report = build(self.config)
        self.assertEqual(0, report.counts["train"])
        self.assertIn("source_conflict", json.loads(report.manifests["review"].read_text())["reasons"])

    def test_edge_timing_controls_admission(self):
        pcm = np.arange(16000, dtype="<i2") + 10
        path = "runs/source.flac"
        sf.write(self.root / path, pcm, 16000)
        sha = hashlib.sha256((self.root / path).read_bytes()).hexdigest()
        save(self.root, "dataset_v2/sources.json", {"v": dict(path=path, sha256=sha, frames=16000)})
        key = "yt:v:0:16000"
        audio = dict(path=path, clip=path, start_frame=0, end_frame=16000, frames=16000,
                     rate=16000, flac_sha256=sha, pcm_sha256=hashlib.sha256(pcm).hexdigest())
        words = ["хуй"]
        label = dict(words=words, source="asr", quality="weak")
        row = dict(id=key, group="yt:v", origin="v2", n=1, audio=audio,
                   profanity=label, training_allowed=False)
        data = json.dumps(row)
        save(self.root, "dataset_v2/combined.jsonl", data)
        save(self.root, "label_audit_018/phrases.csv", "")
        window = dict(row, asr="хуй", ref="", video_id="v", timing_flags=["wide_segment"],
                      profanity=dict(label, matches={"asr": words, "ref": []}, risks=[], omitted=[],
                                     tier="weak", pending=False, luna={"quarantine": []}, categories=["core"]))
        save(self.root, "dataset_v2/windows.jsonl", window)
        path = self.root / "runs/label_audit_019/stock.jsonl"
        stock = json.loads(path.read_text())
        stock.update(id=key, origin="v2", group="yt:v", words=words, source="asr")
        stock["runtime"]["input_sha256"] = hashlib.sha256(data.encode()).hexdigest()
        path.write_text(json.dumps(stock))
        for kind, end, accepted in [("contained", 0.9, 2), ("crossing", 1.1, 0), ("contained", 1.1, 0)]:
            edge = dict(id=key, source="asr", words=words, start=0, end=1, flags=False,
                        kind=kind, matched=[[1, "хуй", 0.5, end, []]])
            save(self.root, "edge_probe/windows.jsonl", edge)
            report = build(BuildConfig(self.root, self.root / f"{kind}-{end}"))
            self.assertEqual(accepted, report.counts["train"])

    def test_frozen_snapshot_rejects_substituted_inputs(self):
        with self.assertRaisesRegex(ValueError, "snapshot"):
            build(BuildConfig(self.root, frozen=True))

    def test_order_and_true_repeats(self):
        words = ["хуй", "блять", "хуй"]
        path = self.root / "runs/dataset_v2/combined.jsonl"
        row = json.loads(path.read_text())
        row["original"].update(words=words, matches={"ref": words}, ref="Хуй, блять, хуй!")
        row["profanity"]["words"] = words
        path.write_text(json.dumps(row))
        save(self.root, "label_audit_018/phrases.csv", "")
        stock_path = self.root / "runs/label_audit_019/stock.jsonl"
        stock = json.loads(stock_path.read_text())
        stock["runtime"]["input_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        for text, reason in [("Хуй блять хуй", "corroborated"), ("Хуй хуй блять", "order"),
                             ("Хуй блять", "multiplicity"), ("Хуй блять ахуй", "multiplicity")]:
            stock_path.write_text(json.dumps(dict(stock, words=words, transcript=text)))
            report = build(BuildConfig(self.root, self.root / text))
            result = json.loads(report.manifests["positives"].read_text())
            self.assertEqual(reason, result["reason"])
            self.assertEqual(words, result["words"])
