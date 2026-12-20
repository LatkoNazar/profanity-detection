def _distance(reference, prediction, substitution_cost=1):
    previous = list(range(len(prediction) + 1))
    for i, token in enumerate(reference, 1):
        current = [i]
        for j, found in enumerate(prediction):
            replace = previous[j] + (0 if token == found else substitution_cost)
            current.append(min(replace, current[-1] + 1, previous[j+1] + 1))
        previous = current
    return previous[-1]


def _counts(target, predicted, texts):
    reference, hypothesis = texts
    unmatched = _distance(target, predicted, substitution_cost=2)
    missed = int(bool(reference) and not hypothesis)
    return dict(target_tokens=len(target), predicted_tokens=len(predicted),
                token_matches=(len(target) + len(predicted) - unmatched) // 2,
                token_errors=_distance(target, predicted),
                target_characters=len(reference), character_errors=_distance(reference, hypothesis),
                fp=int(not reference and bool(hypothesis)), fn=missed, empty_positive=missed)


def _ratio(count, total):
    return count / total if total else None


def evaluate(target_ids, predicted_ids, texts):
    clips = [_counts(list(target), list(prediction), pair)
             for target, prediction, pair in zip(target_ids, predicted_ids, texts, strict=True)]
    if not clips:
        raise ValueError("Expected at least one clip")
    totals = {key: sum(clip[key] for clip in clips) for key in clips[0]}
    totals.update(token_f1=_ratio(2 * totals["token_matches"],
                                  totals["target_tokens"] + totals["predicted_tokens"]),
                  ter=_ratio(totals["token_errors"], totals["target_tokens"]),
                  cer=_ratio(totals["character_errors"], totals["target_characters"]))
    return dict(metrics=totals, clips=clips)
