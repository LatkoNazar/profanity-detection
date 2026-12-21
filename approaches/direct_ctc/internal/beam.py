from profanity_detector.facade import decode_frames, trie


def decode_beam(logits, alphabet, root, width=16):
    return decode_frames(logits.double().log_softmax(-1).tolist(), alphabet, root, width)
