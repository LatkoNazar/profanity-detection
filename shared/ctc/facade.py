from .internal.comparison import benchmark, compare_head

__all__ = ["benchmark", "compare_head", "prepare_probe"]


def prepare_probe(root, folder, series):
    from .internal.comparison import prepare

    source = root / "runs/direct008/e04/d1bc07bb875a48019d2369748bfb410d/results"
    return prepare(root, folder, source, series, True)
