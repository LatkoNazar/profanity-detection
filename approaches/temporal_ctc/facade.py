from approaches.direct_ctc import facade as ctc
from shared.ctc.facade import compare_head


def train(root, *, state, config, data=None, seed=42, lr=0.001):
    if config.get("series", "e09") != "e09":
        raise ValueError("expected E09")
    return compare_head(root, state, dict(config, series="e09"), data, seed, lr,
                        runner="approaches.temporal_ctc.internal.model")


def detect(audio, *, checkpoint):
    from .internal.model import TemporalHead

    return ctc.detect(audio, checkpoint=checkpoint, factory=TemporalHead)


def frame_scores(features, *, checkpoint):
    from .internal.model import TemporalHead

    return ctc.frame_scores(features, checkpoint=checkpoint, factory=TemporalHead)


def benchmark(features, *, checkpoint):
    from .internal.model import TemporalHead

    return ctc.benchmark(features, checkpoint=checkpoint, factory=TemporalHead)


def temporal_head(width, alphabet):
    from .internal.model import TemporalHead

    return TemporalHead(width, alphabet)
