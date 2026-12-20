import csv
import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from .internal.background import screen
from .internal.labels import EXTRA_SIGNALS, classify, coverage
from .internal.repair import repair
from .internal.snapshot import verify
from .internal.sources import attach, controls, digest, index, positives, records


@dataclass(frozen=True)
class BuildConfig:
    root: Path
    output: Path | None = None
    seed: int = 42
    frozen: bool = False
    model: str = "TinyASR en-ru-uk"
    reviews: Path | None = None


@dataclass(frozen=True)
class BuildReport:
    output: Path
    manifests: dict[str, Path]
    counts: dict[str, int]


def _audit(config):
    root = config.root
    if config.frozen:
        verify(root)
    paths = {k: root / "runs" / v for k, v in dict(
        edges="edge_probe/windows.jsonl", combined="dataset_v2/combined.jsonl", windows="dataset_v2/windows.jsonl",
        phrases="label_audit_018/phrases.csv", stock="label_audit_019/stock.jsonl",
        dev="direct018/dev/manifest.json", control="direct007/validation.json",
        legacy="luna02/input/source.jsonl").items()}
    with paths["phrases"].open() as stream:
        rows = list(csv.DictReader(stream))
    phrases = {(r["split"], r["id"], r["expression"]): r for r in rows}
    if len(phrases) != len(rows):
        raise ValueError("duplicate phrase")
    held, groups, reserved = controls(root, paths, phrases)
    windows = index(records(paths["windows"]))
    edges = index(records(paths["edges"]))
    pairs = positives(root, paths["combined"], windows, edges, phrases, groups, reserved)
    hashes = {str(p.relative_to(root)): digest(p) for p in paths.values()}
    stock, runtime = attach(root, paths["stock"], pairs, hashes["runs/dataset_v2/combined.jsonl"], config.model)
    decisions = [r for r, _ in pairs]
    forms = EXTRA_SIGNALS | {w for r in decisions for w in r["words"]}
    for row, source in pairs:
        classify(row, source, stock[row["id"]], forms)
    summary = dict(version="v3", frozen=config.frozen,
                   tiers=Counter(r["tier"] for r in decisions), seed=config.seed, runtime=runtime, input_sha256=hashes,
                   phrases=Counter(r["split"] for r in rows), forms=coverage(decisions),
                   reasons=Counter(reason for r in decisions for reason in r["reasons"]))
    return decisions, held, list(windows.values()), groups, reserved, forms, summary


def _publish(output, manifests, summary):
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as directory:
        stage = Path(directory)
        hashes = {}
        for name, rows in manifests.items():
            path = stage / f"{name}.jsonl"
            with path.open("w") as stream:
                for row in rows:
                    print(json.dumps(row, ensure_ascii=False, separators=(",", ":")), file=stream)
            hashes[path.name] = digest(path)
        counts = {name: len(rows) for name, rows in manifests.items()}
        summary.update(counts=counts, manifest_sha256=hashes)
        (stage / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        stage.rename(output)
    return BuildReport(output, {name: output / f"{name}.jsonl" for name in manifests}, counts)


def build(config: BuildConfig) -> BuildReport:
    version = "dataset_v3_1" if config.reviews is not None else "dataset_v3"
    output = config.output or config.root / "runs" / version
    if output.exists():
        raise FileExistsError(output)
    if config.reviews is not None:
        return _publish(output, *repair(config))
    rows, held, windows, groups, reserved, forms, summary = _audit(config)
    accepted = [row for row in rows if row["selected"]]
    rejected = [row for row in rows if not row["selected"]]
    rejected.sort(key=lambda r: (r["tier"] != "timing_review", r["tier"] != "boundary_review",
                                 min(summary["forms"]["before"][w] for w in r["words"]), r["id"]))
    backgrounds, queue, stats = screen(config.root, windows, accepted, groups, reserved, forms, config.seed)
    if {r["group"] for r in queue}.intersection(r["group"] for r in rows):
        raise ValueError("discovery overlaps positive group")
    negatives = [r for r in backgrounds if r["selected"]]
    if len(negatives) != len(accepted):
        raise ValueError("unbalanced sample")
    summary.update(background=stats, accepted=len(accepted),
                   sources={name: Counter(r["group"] for r in items) for name, items in
                            dict(before=rows, after=accepted, background=negatives).items()})
    manifests = dict(positives=rows, controls=held, review=rejected, background=backgrounds,
                     train=accepted + negatives, discovery=queue)
    return _publish(output, manifests, summary)
