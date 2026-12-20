from approaches.direct_ctc import facade as ctc
from shared.ctc.facade import compare_head


def train(root, *, state, config, data=None, seed=42, lr=0.001):
    if config.get("series", "e10") != "e10":
        raise ValueError("expected E10")
    return compare_head(root, state, dict(config, series="e10"), data, seed, lr,
                        runner="approaches.transformer_ctc.internal.model")


def detect(audio, *, checkpoint):
    from .internal.model import TransformerHead

    return ctc.detect(audio, checkpoint=checkpoint, factory=TransformerHead)


def frame_scores(features, *, checkpoint):
    from .internal.model import TransformerHead

    return ctc.frame_scores(features, checkpoint=checkpoint, factory=TransformerHead)


def benchmark(features, *, checkpoint):
    from .internal.model import TransformerHead

    return ctc.benchmark(features, checkpoint=checkpoint, factory=TransformerHead)
