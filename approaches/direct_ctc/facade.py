import json
import os
import subprocess
from pathlib import Path
from time import perf_counter


def prepare(root, output):
    from .internal.data import prepare as build

    return build(root, output)


def detect(audio, *, checkpoint, factory=None):
    from .internal.model import detect as predict

    return predict(audio, Path(checkpoint), factory)


def train(root, *, state, steps=500, seed=42, lr=None, config=None, data=None):
    mode = None
    if config is not None:
        mode = config.get("series") or ("e04" if data and data.get("version") == "v2" else None)
    if mode == "e08":
        from shared.ctc.facade import compare_head

        return compare_head(root, state, config, data, seed, .001 if lr is None else lr,
                            runner="approaches.direct_ctc.internal.series")
    if lr is None:
        lr = 0.001 if mode else 0.003
    if mode in ("e04", "e05", "probe-e05") and lr != 0.001:
        raise ValueError(f"{mode.upper()} requires a learning rate of 0.001")
    if config is not None:
        from .internal.experiment import train_balanced

        return train_balanced(root, state, config, data, seed, lr, mode)
    if not isinstance(steps, int) or steps < 1:
        raise ValueError("steps must be a positive integer")
    from shared.tracking.facade import create_run
    from .internal.model import digest

    if not (root / "checkpoints/gpuenv/bin/python").is_file():
        raise FileNotFoundError(root / "checkpoints/gpuenv/bin/python")
    start = perf_counter()
    base = root.resolve() / "checkpoints"
    client, run_id = create_run(state, "direct-ctc", {"purpose": "cpu-overfit"})
    folder = state.resolve() / run_id
    try:
        folder.mkdir()
        plan = prepare(root, folder)
        artifacts = folder / "results"
        artifacts.mkdir()
        (folder / "plan.json").rename(artifacts / "plan.json")
        config = dict(steps=steps, seed=seed, lr=lr, optimizer="AdamW", device="cpu",
                      policy="agreed core + unflagged background", clips=len(plan),
                      dataset=digest(artifacts / "plan.json"),
                      weights=digest(base / "tinyasr/checkpoints/float32/en-ru-uk/model.safetensors"))
        (artifacts / "config.json").write_text(json.dumps(config))
        for key, value in config.items():
            client.log_param(run_id, key, value)
        subprocess.run([base / "gpuenv/bin/python", "-m", "approaches.direct_ctc.internal.model",
                        base, artifacts], check=True, env=dict(os.environ, CUDA_VISIBLE_DEVICES="",
                                                              OMP_NUM_THREADS="2"))
        metrics = json.loads((artifacts / "metrics.json").read_text())
        metrics["total_seconds"] = perf_counter() - start
        for key, value in metrics.items():
            client.log_metric(run_id, key, value)
        client.log_artifacts(run_id, str(artifacts))
        client.set_terminated(run_id)
        return dict(run_id=run_id, checkpoint=str(artifacts / "head.pt"), **metrics)
    except BaseException:
        client.set_terminated(run_id, status="FAILED")
        raise


def dataset(root):
    from .internal.balanced import dataset as build

    return build(root)


def plan_epoch(dataset, *, seed, epoch, recipe="original"):
    from .internal.balanced import plan_epoch as plan

    return plan(dataset, seed=seed, epoch=epoch, recipe=recipe)


def evaluate(predictions):
    from .internal.scoring import evaluate as score

    return score(predictions)


def dataset_v2(root, *, manifest, validation):
    from .internal.v2 import load

    return load(root, manifest, validation)


def audit(root, *, plans, validation, manifest):
    from .internal.audit import inspect_data

    return inspect_data(root, plans, validation, manifest)


def frame_scores(features, *, checkpoint, factory=None):
    from .internal.model import scores

    return scores(features, Path(checkpoint), factory)


def beam_decoder(alphabet, vocabulary):
    from .internal.beam import decode_beam, trie

    root = trie(vocabulary, alphabet)

    def decode(logits, *, width=16):
        return decode_beam(logits, alphabet, root, width)

    return decode


def predict_cached(head, cache, rows, *, batch_size, alphabet, vocabulary=None):
    from .internal.beam import trie
    from .internal.series import predict

    lexicon = None if vocabulary is None else trie(vocabulary, alphabet)
    return predict(head, cache, rows, batch_size, alphabet, lexicon)


def run_head(base, folder, cache, factory, codec=None):
    from .internal.series import run

    return run(base, folder, cache, factory, codec)


def benchmark(features, *, checkpoint, factory=None):
    from shared.ctc.facade import benchmark as measure
    from .internal.model import load_head

    return measure(load_head(checkpoint, factory), features)


def cached_batches(cache, rows, *, batch_size, alphabet):
    from .internal.series import batches

    return batches(cache, rows, batch_size, alphabet)


def stack_features(root, rows, weights, cache):
    from .internal.stacks import extract

    return extract(root, rows, weights, cache)


def feature_batch(values, rows, alphabet):
    from .internal.model import batch

    return batch(values, rows, alphabet)


def calibration_dev(root, *, state, manifest_only=False):
    from .internal.dev import prepare_dev

    return prepare_dev(root, state.resolve(), manifest_only)
