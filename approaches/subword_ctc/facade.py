from functools import partial
from pathlib import Path

from approaches.temporal_ctc.facade import temporal_head
from shared.ctc.facade import compare_head
from .internal.codec import load, tokenizer
from .internal.experiment import prepare

SERIES = {128: "e11", 256: "e12", 512: "e13"}


def train(root, *, state, size, probe=False):
    return compare_head(root, state, dict(series=SERIES[size], probe=probe), None, 42, .001,
                        runner="approaches.subword_ctc.internal.runner", setup=partial(prepare, size=size))


def predict(features, *, checkpoint):
    import torch

    state = torch.load(checkpoint, weights_only=True, map_location="cpu")
    codec = load(Path(checkpoint).parent, state["tokenizer_sha256"])
    head = temporal_head(state["width"], codec)
    head.load_state_dict(state["head"])
    with torch.inference_mode():
        return codec.decode(head.eval()(torch.from_numpy(features)).argmax(-1).tolist())


def diagnose(root, *, state, size):
    from .internal.replay import replay

    return replay(Path(root).resolve(), Path(state).resolve(), SERIES[size])


def probe_plan(root):
    from .internal.probes import subset

    return subset(Path(root), 512)


def probe_stacks(root, *, state, smoke=False):
    from .internal.probes import compare

    return compare(Path(root).resolve(), Path(state).resolve(), smoke)
