import json
import re


def exported_weights(directory, manifest_sha256=None):
    manifest = directory / "export.json"
    if not manifest.is_file():
        raise FileNotFoundError(f"Missing {manifest}. Run python -m approaches.tinyasr_finetuned.export --run RUN")
    info = json.loads(manifest.read_text())
    for key in ("sha256", "checkpoint_sha256"):
        if not re.fullmatch("[0-9a-f]{64}", info[key]):
            raise ValueError(f"invalid {key} in {manifest}")
    if manifest_sha256 is not None and info.get("manifest_sha256") != manifest_sha256:
        raise ValueError("manifest drift from frozen TinyASR evaluation")
    if info["end_step"] <= 0 or not info["run_id"]:
        raise ValueError("expected a completed training run")
    weights = directory / f'{info["sha256"]}.tzf.gz'
    if not weights.is_file():
        raise FileNotFoundError(f"Missing exported weights {weights}")
    return weights, info["sha256"]


def convert(checkpoint, pack, output, step):
    import torch
    from safetensors.torch import load_file
    from export_tzf2 import main

    state = torch.load(checkpoint, map_location="cpu", weights_only=False)
    if state.get("batch_idx_train") != int(step):
        raise ValueError("checkpoint step disagrees with training run")
    baseline = load_file(str(pack / "model.safetensors"))
    model = {k.removeprefix("module."): v for k, v in state["model"].items()}
    changed = False
    for name, original in baseline.items():
        tensor = model[name]
        if tensor.shape != original.shape or not torch.isfinite(tensor).all():
            raise ValueError(f"invalid tensor {name}")
        if name.endswith(".weight") and not torch.equal(original, tensor):
            changed = True
    if not changed:
        raise ValueError("checkpoint still contains the initial weights")
    del model, state, baseline
    main(checkpoint, str(pack / "tokenizer"), output, "all=4g64,join=8,dec=8,embed=8", 16)


if __name__ == "__main__":
    from pathlib import Path
    import sys

    convert(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4])
