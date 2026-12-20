from .internal.comparison import benchmark, compare_head

__all__ = ["benchmark", "compare_head", "prepare_probe", "prepare_comparison"]


def prepare_probe(root, folder, series):
    return prepare_comparison(root, folder, series, probe=True)


def prepare_comparison(root, folder, series, *, probe):
    from .internal.comparison import prepare

    source = root / "runs/direct008/e04/d1bc07bb875a48019d2369748bfb410d/results"
    return prepare(root, folder, source, series, probe)
