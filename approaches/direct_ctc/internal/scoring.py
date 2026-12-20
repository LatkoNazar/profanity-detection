from operator import eq


def ordered_hits(expected, predicted, similarity=eq):
    previous = [0] * (len(predicted) + 1)
    for word in expected:
        current = [0]
        for j, found in enumerate(predicted):
            current.append(max(previous[j] + similarity(word, found), current[-1], previous[j+1]))
        previous = current
    return previous[-1]


def distance(a, b):
    previous = list(range(len(b) + 1))
    for i, left in enumerate(a, 1):
        current = [i]
        for j, right in enumerate(b):
            current.append(min(previous[j] + (left != right), current[-1] + 1, previous[j+1] + 1))
        previous = current
    return previous[-1]


def similarity(a, b):
    return 1 - distance(a, b) / max(len(a), len(b), 1)


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def additional_scores(rows, total_words):
    pairs = [(r["words"], r["prediction"]) for r in rows]
    tp = sum(bool(a) and bool(b) for a, b in pairs)
    fp = sum(not a and bool(b) for a, b in pairs)
    fn = sum(bool(a) and not b for a, b in pairs)
    partial = sum(ordered_hits(a, b, similarity) for a, b in pairs)
    scores = dict(tp=tp, fp=fp, fn=fn, tn=len(rows)-tp-fp-fn,
                  presence_f1=ratio(2*tp, 2*tp+fp+fn), partial_f1=ratio(2*partial, total_words))
    for separator, suffix in ((" ", ""), ("", "_no_spaces")):
        strings = [(separator.join(a), separator.join(b)) for a, b in pairs]
        length = sum(len(a) for a, b in strings)
        edits = sum(distance(a, b) for a, b in strings)
        scores["reference_chars" + suffix] = length
        scores["edits" + suffix] = edits
        scores["cer" + suffix] = ratio(edits, length)
        if separator:
            matched = sum(ordered_hits(a, b) for a, b in strings)
            scores["character_f1"] = ratio(2*matched, length + sum(len(b) for a, b in strings))
    return scores


def evaluate(rows):
    metrics = {}
    for quality in ("", "agreed", "weak"):
        subset = [r for r in rows if not quality or r["quality"] == quality]
        prefix = quality + "_" if quality else ""
        expected = sum(len(r["words"]) for r in subset)
        predicted = sum(len(r["prediction"]) for r in subset)
        hits = sum(ordered_hits(r["words"], r["prediction"]) for r in subset)
        exact = sum(r["words"] == r["prediction"] for r in subset)
        for key, value in additional_scores(subset, expected + predicted).items():
            metrics[prefix + key] = value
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
