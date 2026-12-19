import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import soundfile as sf

from shared.tracking.facade import create_run


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_json(path):
    return json.loads(path.read_bytes())


def cut(dataset, row, max_duration):
    audio = (dataset / row["audio"]).resolve()
    uid = row["id"]
    if not audio.is_relative_to(dataset) or not row["text"].strip() or not row["group"]:
        raise ValueError(f"Invalid example {uid}")
    pcm, rate = sf.read(audio, dtype="int16")
    duration = len(pcm) / rate
    if (pcm.ndim != 1 or rate != 16000 or not 1 <= duration <= min(30.5, max_duration)
            or hashlib.sha256(pcm.astype("<i2")).hexdigest() != uid or row["lang"] not in ("en", "ru", "uk")):
        raise ValueError(f"Invalid PCM, language or duration for {uid}")
    segment = dict(id=uid, start=0.0, duration=duration, channel=0)
    source = dict(type="file", channels=[0], source=str(audio))
    recording = dict(id=uid, sources=[source], sampling_rate=rate, num_samples=len(pcm),
                     duration=duration, channel_ids=[0])
    supervision = dict(**segment, recording_id=uid, text=row["text"], language=row["lang"])
    return dict(**segment, type="MonoCut", recording=recording, supervisions=[supervision])


def write_cuts(args, snapshot, prior):
    dataset = args.dataset.resolve()
    seen = set(prior)
    train_groups = set()
    for split in ("train", "dev"):
        data = (dataset / f"{split}.jsonl").read_bytes()
        if not data.strip() or hashlib.sha256(data).hexdigest() != snapshot[f"{split}_sha256"]:
            raise ValueError(f"Empty or modified {split} split")
        with (args.output / f"{split}.jsonl").open("x") as stream:
            for line in data.splitlines():
                row = json.loads(line)
                if row["id"] in seen or (split == "dev" and row["group"] in train_groups):
                    raise ValueError("Duplicate audio or overlapping sources")
                seen.add(row["id"])
                if split == "train":
                    train_groups.add(row["group"])
                print(json.dumps(cut(dataset, row, args.max_duration)), file=stream)
        if split == "train" and sorted(seen) != snapshot["train_ids"]:
            raise ValueError("Unexpected cumulative training IDs")
    lines = (args.output / "train.jsonl").read_bytes().splitlines(keepends=True)
    mix = {}
    for index in range(2):
        shard = args.output.resolve() / f"train-{index}.jsonl"
        rows = lines[index::2] or lines
        shard.write_bytes(b"".join(rows))
        mix[str(shard)] = len(rows)
    (args.output / "mix.json").write_text(json.dumps(mix))


def initialize(parent, snapshot, model):
    if not parent:
        if snapshot["parent_sha256"] is not None:
            raise ValueError("Incremental data requires --parent")
        return model, 1000, [], None
    result = read_json(parent / "result.json")
    previous = parent / "snapshot.json"
    metadata = read_json(previous)
    weights = parent / "exp/epoch-1.pt"
    if (digest(previous) != snapshot["parent_sha256"] or result["snapshot_sha256"] != snapshot["parent_sha256"]
            or metadata["dev_sha256"] != snapshot["dev_sha256"]
            or metadata["manifest_sha256"] != snapshot["manifest_sha256"]
            or result["base_sha256"] != digest(model) or result["checkpoint_sha256"] != digest(weights)):
        raise ValueError("Parent does not match dataset or checkpoint")
    return weights, result["end_step"], metadata["train_ids"], result["run_id"]


def instrument(source, warmup, steps):
    loop = "    for batch_idx, batch in enumerate(train_dl):\n"
    end = '    loss_value = tot_loss["loss"] / tot_loss["frames"]\n'
    before, _, body = source.partition(loop)
    if source.count(loop) != 1 or body.count(end) != 1:
        raise ValueError("Unexpected TinyASR training loop")
    setup = ("    from batch_profile import Profile\n"
             f"    profile = Profile(torch.cuda, {warmup}, {steps}, params.exp_dir.parent / 'profile.json')\n")
    return before + setup + loop + body.replace(end, "        profile.after_batch(batch)\n" + end)


def prepare_recipe(train, out, args):
    recipe = shutil.copytree(train, out / "recipe", ignore=shutil.ignore_patterns("__pycache__"))
    script = recipe / "zipformer_v9a/train.py"
    source = script.read_text().replace("import argparse", "import argparse\nimport os", 1)
    if args.profile_warmup is not None:
        source = instrument(source, args.profile_warmup, args.steps)
        shutil.copyfile(Path(__file__).with_name("profiling.py"), script.with_name("batch_profile.py"))
    script.write_text(source.replace("copyfile(src=filename, dst=", "os.link(src=filename, dst="))
    checkpoint = recipe / "checkpoint.py"
    checkpoint.write_text(checkpoint.read_text().replace(
        "    checkpoint = torch.load", "    with torch.serialization.safe_globals([type(Path())]):\n        checkpoint = torch.load"))
    return recipe


def launch(args):
    train = args.upstream / "train"
    base = args.upstream / "checkpoints/float32/en-ru-uk"
    model = base / "model.safetensors"
    snapshot_bytes = (args.dataset / "snapshot.json").read_bytes()
    snapshot = json.loads(snapshot_bytes)
    init, start, prior, parent = initialize(args.parent, snapshot, model)
    out = args.output
    out.mkdir(parents=True, exist_ok=False)
    write_cuts(args, snapshot, prior)
    (out / "snapshot.json").write_bytes(snapshot_bytes)
    if args.execute:
        from ..fetch import verify
        verify(args.upstream)
        train = prepare_recipe(train, out, args)
    if args.execute or args.check_tokenizer:
        subprocess.run([args.python, Path(__file__).with_name("eligibility.py"), train / "support",
                        base / "tokenizer", out / "train.jsonl"], check=True)
    end = start + args.steps
    config = train / "recipes/zipformer_tdt.json"
    if config.is_file():
        settings = read_json(config)
        settings["args"]["num-workers"] = args.workers
        if not args.execute:
            config = out / "zipformer_tdt.json"
        config.write_text(json.dumps(settings))
    command = [args.python, train / "run.py", "--config", config,
               "--icefall-root", args.icefall_root, "--init", init, "--tok-dir", base / "tokenizer",
               "--exp-dir", out / "exp", "--mix", out / "mix.json", "--dev", out / "dev.jsonl",
               "--langs", "en,ru,uk", "--start-step", str(start), "--end-step", str(end),
               "--cooldown", str(min(args.steps, 2500)), "--max-duration", str(args.max_duration)]
    if not args.execute:
        subprocess.run([*command, "--dry-run"], check=True)
        return

    if args.profile_warmup is not None:
        subprocess.run(command, check=True)
        return

    params = dict(recipe_sha256=digest(train / "zipformer_v9a/train.py"), num_workers=args.workers,
                  start_step=start, end_step=end, steps=args.steps, max_duration=args.max_duration,
                  base_sha256=digest(model), init_sha256=digest(init),
                  snapshot_sha256=digest(out / "snapshot.json"), parent=parent)
    client, run_id = create_run(args.state, "tinyasr-adaptation", {"parent": parent or "original"})
    try:
        for key, value in params.items():
            client.log_param(run_id, key, str(value))
        for path in out.glob("*.json*"):
            client.log_artifact(run_id, str(path), "data")
        subprocess.run(command, check=True)
        checkpoint = out / "exp/epoch-1.pt"
        result = dict(**params, run_id=run_id, checkpoint_sha256=digest(checkpoint))
        client.set_tag(run_id, "checkpoint_sha256", result["checkpoint_sha256"])
        client.log_artifact(run_id, str(out / "exp/launch.json"))
        client.log_dict(run_id, result, "result.json")
        client.set_terminated(run_id)
    except BaseException:
        client.set_terminated(run_id, "FAILED")
        raise
    (out / "result.json").write_text(json.dumps(result, indent=2))
