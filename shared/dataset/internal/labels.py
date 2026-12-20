import json
import re
from collections import Counter


UNCERTAIN = set("""
йб ёп йоп йобен нах пнх йобтудей йобтудейтудей йобтудий йоптудий наху якохує вахуюху блядьпшник блядься йоптут єбатьки піздабо
блядькажи нахуйпершого прикольнахуй хуййго єбатья єбатьти блястоять нихуяло ёптвою йоптвою
""".split())
EXTRA_SIGNALS = UNCERTAIN | {"ёбтвой", "ахуеть", "бляры", "охуе", "боєбав", "розйобю", "їбую"}
PHRASE_HEADS = {"ёб", "йоб", "ёбаный", "ёп", "йб", "хуй", "хуя", "йоп", "ніхуй", "нихуя", "йобен"}
PHRASE_TAILS = {"на хуй", "пошёл на хуй", "пошли вы все нах"}


def terms(matches):
    result = []
    for expression in matches:
        parts = expression.casefold().split()
        if len(parts) == 1 or parts[0] in PHRASE_HEADS:
            result.append(parts[0])
        elif expression.casefold() in PHRASE_TAILS:
            result.append(parts[-1])
        else:
            raise ValueError(f"unknown phrase {expression}")
    return result


def derive(split, source, phrases):
    if not source["words"]:
        return []
    channel = source["source"]
    matches = source["matches"][channel]
    if " ".join(matches).split() != source["words"]:
        raise ValueError(f"inconsistent labels {source['id']}")
    for expression in matches:
        if len(expression.split()) > 1:
            row = phrases.pop((split, source["id"], expression))
            if (row["source"] != channel or int(row["source_n"]) != source["n"]
                    or row["source_text"] != source[channel]
                    or json.loads(row["words_json"]) != source["words"]
                    or json.loads(row["matches_json"]) != matches):
                raise ValueError(f"inconsistent phrase {source['id']}")
    return terms(matches)


def extract(text, forms):
    return [w for w in re.findall(r"\w+(?:[-'’ʼ]\w+)*", text.casefold()) if w in forms]


def timing(row, source):
    edge = row["edge"]
    audio = row["audio"]
    start, end = edge["start"], edge["end"]
    if (edge["words"] != row["words"] or edge["source"] != source["source"]
            or start * 16000 != audio["start_frame"] or end * 16000 != audio["end_frame"]):
        raise ValueError(f"timing linkage {row['id']}")
    if set(source["timing_flags"]) - {"wide_segment", "wide_cue", "corrected_chunk"}:
        return "timing_conflict"
    if edge["kind"] == "uncorroborated":
        return "missing_timing"
    if edge["kind"] != "contained" or edge["flags"]:
        return "timing_conflict"
    last = start
    for _, _, lo, hi, flags in edge["matched"]:
        if flags or not last <= lo < hi <= end:
            return "timing_conflict"
        last = hi
    if [match[1] for match in edge["matched"]] != row["words"]:
        return "timing_conflict"
    return "contained"


def classify(row, source, stock, forms):
    target = row["words"]
    observed = extract(stock["transcript"], forms)
    evidence = {k: extract(source[k], forms) for k in ("asr", "ref")}
    reasons = []
    if any("-" in w or w in UNCERTAIN for w in target):
        reasons.append("uncertain_form")
    if row["origin"] == "007" and source["n"] in {98441, 22445, 18008}:
        reasons.append("possible_name")
    if row["origin"] == "v2":
        if source["n"] in {4973, 5536, 5777, 13598}:
            reasons.append("suspect_transcription")
        masks = re.findall(r"\[\s*_+\s*\]", source["ref"])
        if "*" in source["ref"] or masks and len(masks) + len(evidence["ref"]) != len(target):
            reasons.append("ambiguous_mask")
        row["timing"] = timing(row, source)
        if row["timing"] != "contained":
            reasons.append(row["timing"])
        if source["risks"] or source["pending"] or source["luna"]["quarantine"] or "unclear" in source["categories"]:
            reasons.append("uncertain_source")
    if source["omitted"] or evidence[source["source"]] != target or any(
            words and words != target for words in evidence.values()):
        reasons.append("source_conflict")
    if observed != target:
        if Counter(observed) == Counter(target):
            reasons.append("order")
        elif set(observed) == set(target):
            reasons.append("multiplicity")
        elif not observed:
            reasons.append("no_stock_match")
        else:
            reasons.append("stock_conflict")
    if not reasons:
        tier = "strict"
    elif reasons == ["timing_conflict"]:
        tier = "boundary_review"
    elif reasons == ["missing_timing"]:
        tier = "timing_review"
    elif observed == target:
        tier = "source_review"
    elif not observed:
        tier = "unconfirmed"
    else:
        tier = "sequence_dispute"
    row.update(stock=stock, observed=observed, evidence_words=evidence, tier=tier,
               reasons=reasons, selected=not reasons, reason=reasons[0] if reasons else "corroborated")


def coverage(rows):
    def counts(items):
        return Counter(word for row in items for word in row["words"])
    before = counts(rows)
    after = counts(r for r in rows if r["selected"])
    lost = sorted(before.keys() - after.keys())
    tiers = {tier: counts(r for r in rows if r["tier"] == tier) for tier in sorted({r["tier"] for r in rows})}
    return dict(before=before, after=after, lost=lost, tiers=tiers,
                singletons=sum(n == 1 for n in before.values()),
                retained_singletons=sum(n == 1 and w in after for w, n in before.items()))
