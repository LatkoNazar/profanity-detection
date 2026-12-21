from math import exp, inf, log1p


def trie(words, alphabet):
    if not isinstance(alphabet, str):
        return alphabet.lexicon(words)
    root = {}
    for word in sorted(words):
        node = root
        for c in word:
            node = node.setdefault(c, {})
        node[" "] = root
    return root


def add(x, y):
    if x < y:
        x, y = y, x
    return x if y == -inf else x + log1p(exp(y - x))


def decode_beam(logits, alphabet, root, width=16):
    frames = logits.double().log_softmax(-1).tolist()
    best = search(frames, alphabet, root, width)
    if best is None and width == 16:
        best = search(frames, alphabet, root, 32)
    if best is None:
        return []
    return "".join(best).split() if isinstance(alphabet, str) else alphabet.words(best)


def search(frames, alphabet, root, width):
    tokens = not isinstance(alphabet, str)
    terminal = None if tokens else " "
    beam = {(): [0., -inf, root]}
    for t, frame in enumerate(frames):
        scores = frame if tokens else dict(zip(alphabet, frame))
        candidates = {}
        for prefix, (blank, emitted, node) in beam.items():
            total = add(blank, emitted)
            current = candidates.setdefault(prefix, [-inf, -inf, node])
            current[0] = total + frame[0]
            last = prefix[-1] if prefix else None
            if prefix:
                current[1] = add(current[1], emitted + scores[last])
            for char, child in node.items():
                if char is None:
                    continue
                previous = blank if last == char else total
                if previous != -inf:
                    entry = candidates.setdefault(prefix + (char,), [-inf, -inf, child])
                    entry[1] = add(entry[1], previous + scores[char])
        if t == len(frames) - 1:
            candidates = {p: v for p, v in candidates.items() if not p or terminal in v[2]}
        beam = dict(sorted(candidates.items(), key=lambda kv: add(*kv[1][:2]), reverse=True)[:width])
    return next(iter(beam), None)
