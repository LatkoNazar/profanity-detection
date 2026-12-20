import hashlib
import io
from itertools import groupby

import sentencepiece as sp


def text(words):
    return " ".join(w.casefold() for w in words if w)


class Codec:
    def __init__(self, model, lines=None):
        self.model = model
        self.lines = lines
        self.sha256 = hashlib.sha256(model).hexdigest()
        self.processor = sp.SentencePieceProcessor(model_proto=model)

    def __len__(self):
        return len(self.processor)

    def encode(self, words):
        ids = self.processor.encode(text(words))
        if 0 in ids:
            raise ValueError("unknown SentencePiece target")
        return ids

    def lexicon(self, words):
        root = {}
        terminals = []
        for word in sorted(words):
            node = root
            for token in self.encode([word]):
                node = node.setdefault(token, {})
            terminals.append(node)
        for node in terminals:
            node[None] = True
            node.update(root)
        return root

    def decode(self, frames):
        return self.words(i for i, _ in groupby(frames) if i)

    def words(self, tokens):
        return self.processor.decode(list(tokens)).split()


def tokenizer(rows, size):
    clips = {}
    for row in rows:
        line = text(row["words"])
        if clips.setdefault(row["id"], line) != line:
            raise ValueError("conflicting labels")
    corpus = list(filter(None, clips.values()))
    model = io.BytesIO()
    sp.SentencePieceTrainer.train(sentence_iterator=iter(corpus), model_writer=model,
                                 model_type="bpe", character_coverage=1.0, vocab_size=size, required_chars="ґэ",
                                 normalization_rule_name="identity", shuffle_input_sentence=False,
                                 bos_id=-1, eos_id=-1, pad_id=-1, unk_id=0, minloglevel=2)
    return Codec(model.getvalue(), len(corpus))


def load(folder, expected):
    model = (folder / "tokenizer.model").read_bytes()
    if hashlib.sha256(model).hexdigest() != expected:
        raise ValueError("tokenizer hash mismatch")
    return Codec(model)
