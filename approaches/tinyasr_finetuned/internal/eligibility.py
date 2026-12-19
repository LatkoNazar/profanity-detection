import json
import os
import sys


def check(support, tokenizer_dir, cuts):
    os.environ.update(V5_LANGS="en,ru,uk", V5_TOK_SIZE="1024", V5_BPE_DROPOUT="0.0")
    os.environ.setdefault("V5_OWN_PIECES", "en,ru,uk")
    sys.path.insert(0, support)
    from v5tok import Tokenizer

    tokenizer = Tokenizer(tokenizer_dir)
    with open(cuts) as stream:
        for line in stream:
            cut = json.loads(line)
            supervision = cut["supervisions"][0]
            tokens = tokenizer.encode(supervision["text"], supervision["language"])
            frames = ((int(cut["duration"] * 100) - 7) // 2 + 1) // 2
            if 2 not in tokens and len(tokens) <= frames - 2:
                return
    raise SystemExit("No usable training cut after TinyASR token and frame checks")


if __name__ == "__main__":
    check(*sys.argv[1:])
