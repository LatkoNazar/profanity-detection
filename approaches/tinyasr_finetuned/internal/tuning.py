import json
import math
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

from shared.tracking.facade import create_run

from .launcher import digest, initialize, read_json


def identity(args):
    snapshot = args.dataset / "snapshot.json"
    model = args.upstream / "checkpoints/float32/en-ru-uk/model.safetensors"
    init, start, _, parent = initialize(args.parent, read_json(snapshot), model)
    return dict(snapshot_sha256=digest(snapshot), init_sha256=digest(init), start_step=start,
                parent=parent or "original")


def command(args, candidate, output, steps):
    cmd = [sys.executable, "-m", "approaches.tinyasr_finetuned.train", "--execute",
           "--dataset", args.dataset, "--output", output, "--state", args.state,
           "--upstream", args.upstream, "--icefall-root", args.icefall_root, "--python", args.python,
           "--steps", str(steps), "--max-duration", str(candidate["max_duration"]),
           "--workers", str(candidate["workers"])]
    if args.parent:
        cmd.extend(["--parent", args.parent])
    return cmd


def measurement(path, reserve):
    raw = read_json(path)
    profile = {key: raw[key] for key in ("gpu", "audio_seconds", "elapsed_seconds", "peak_mib", "total_mib")}
    for key in ("audio_seconds", "elapsed_seconds", "peak_mib", "total_mib"):
        value = profile[key]
        if type(value) not in (float, int) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"Invalid {key}")
    speed = profile["audio_seconds"] / profile["elapsed_seconds"]
    free = profile["total_mib"] - profile["peak_mib"]
    if (free < 0 or not math.isfinite(speed) or speed <= 0 or
            not isinstance(profile["gpu"], str) or not profile["gpu"].strip()):
        raise ValueError("Invalid GPU profile")
    return dict(profile, throughput=speed, status="safe" if free >= reserve else "over_budget")


def probe(args, candidate, log):
    with tempfile.TemporaryDirectory(dir=args.output) as tmp, log.open("xb") as stream:
        out = Path(tmp) / "probe"
        cmd = command(args, candidate, out, args.warmup + args.measure_steps)
        cmd.extend(["--profile-warmup", str(args.warmup)])
        with subprocess.Popen(cmd, stdout=stream, stderr=subprocess.STDOUT, start_new_session=True) as child:
            try:
                child.wait(timeout=args.timeout)
            except BaseException:
                os.killpg(child.pid, signal.SIGKILL)
                raise
        if child.returncode:
            if "cuda out of memory" in log.read_text(errors="replace").lower():
                return dict(status="oom")
            raise RuntimeError(f"Probe failed, see {log}")
        return measurement(out / "profile.json", args.reserve_mib)


def tune(args, candidates):
    initial = identity(args)
    client, run = create_run(args.state, "tinyasr-tuning", {"parent": initial["parent"]})
    report = dict(**initial, run_id=run, attempts=[], winner=None, reserve_mib=args.reserve_mib)
    try:
        try:
            client.log_artifact(run, str(args.output / "plan.json"))
            for key, value in initial.items():
                client.log_param(run, key, value)
            for index, candidate in enumerate(candidates):
                if identity(args) != initial:
                    raise ValueError("Dataset or initial weights changed")
                log = args.output / f"probe-{index}.log"
                attempt = dict(candidate, status="failed", log=log.name)
                report["attempts"].append(attempt)
                print(f"Probe {index + 1}/{len(candidates)} {candidate}", flush=True)
                try:
                    attempt.update(probe(args, candidate, log))
                except Exception as exc:
                    attempt["error"] = str(exc)
                    raise
                print(attempt, flush=True)
                for key in ("max_duration", "workers", "throughput", "peak_mib", "elapsed_seconds", "audio_seconds"):
                    if key in attempt:
                        client.log_metric(run, key, attempt[key], step=index)
            safe = [row for row in report["attempts"] if row["status"] == "safe"]
            if not safe:
                raise RuntimeError("No candidate fits the GPU memory reserve")
            winner = max(safe, key=lambda row: row["throughput"])
            report["winner"] = winner
            client.log_metric(run, "best_throughput", winner["throughput"])
        finally:
            path = args.output / "report.json"
            path.write_text(json.dumps(report, indent=2, allow_nan=False))
            client.log_artifact(run, str(path))
        client.set_terminated(run)
    except BaseException:
        client.set_terminated(run, "FAILED")
        raise
    print("Selected", winner, flush=True)
    if args.train_steps:
        if identity(args) != initial:
            raise ValueError("Dataset or initial weights changed")
        subprocess.run(command(args, winner, args.output / "training", args.train_steps), check=True)
