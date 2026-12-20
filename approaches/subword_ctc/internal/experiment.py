import hashlib
import json

from .codec import tokenizer

E09 = "facb2a386e3b4d2ba8bc7886fbd4d2f5"


def prepare(root, folder, source, *, size):
    baseline = root / "runs/direct013" / E09 / "results"
    config = json.loads((baseline / "config.json").read_text())
    current = json.loads((folder / "config.json").read_text())
    expected = dict(current, series="e09", epochs=5, positives=3276, training_clips_per_epoch=6552, probe=False)
    for key, value in expected.items():
        if key != "source" and config.get(key) != value:
            raise ValueError(f"E09 mismatch {key}")
    for i in range(5):
        name = f"epoch-{i}.json"
        plan = (source / name).read_bytes()
        if hashlib.sha256(plan).hexdigest() != current[f"e04_epoch-{i}_sha256"] or (baseline / name).read_bytes() != plan:
            raise ValueError("E09 plan mismatch")
        if i == 0:
            training = json.loads(plan)["rows"]
    control = json.loads((folder / "validation.json").read_text())
    labels = [(r["id"], r["words"]) for r in control]
    for name in ("validation", "validation-4", "predictions"):
        rows = json.loads((baseline / f"{name}.json").read_text())
        if len(rows) != 64 or [(r["id"], r["words"]) for r in rows] != labels:
            raise ValueError("E09 control mismatch")
    codec = tokenizer(training, size)
    (folder / "tokenizer.model").write_bytes(codec.model)
    return dict(tokenizer_sha256=codec.sha256, corpus_lines=codec.lines, vocab_size=size,
                tokenizer="SentencePiece BPE", baseline=E09, artifacts=str(folder))
