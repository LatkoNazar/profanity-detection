def ordered_hits(expected, predicted):
    previous = [0] * (len(predicted) + 1)
    for word in expected:
        current = [0]
        for j, found in enumerate(predicted):
            current.append(previous[j] + 1 if word == found else max(current[-1], previous[j+1]))
        previous = current
    return previous[-1]


def evaluate(rows):
    metrics = {}
    for quality in ("", "agreed", "weak"):
        subset = [r for r in rows if not quality or r["quality"] == quality]
        prefix = quality + "_" if quality else ""
        expected = sum(len(r["words"]) for r in subset)
        predicted = sum(len(r["prediction"]) for r in subset)
        hits = sum(ordered_hits(r["words"], r["prediction"]) for r in subset)
        exact = sum(r["words"] == r["prediction"] for r in subset)
        metrics.update({
            prefix + "clips": len(subset),
            prefix + "expected_words": expected,
            prefix + "predicted_words": predicted,
            prefix + "hits": hits,
            prefix + "precision": hits / max(predicted, 1),
            prefix + "recall": hits / max(expected, 1),
            prefix + "f1": 2 * hits / max(predicted + expected, 1),
            prefix + "exact_rate": exact / max(len(subset), 1),
        })
    negative = [r for r in rows if not r["words"]]
    metrics["false_positives"] = sum(bool(r["prediction"]) for r in negative)
    metrics["false_positive_rate"] = metrics["false_positives"] / max(len(negative), 1)
    return metrics
