import hashlib
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

REVISION = "27a9038d667b49350b529dfcadb45c210f98be75"
FILES = {
    "web/tinyasr.wasm": "248e159af2ef58c7fbfa7f6258520de76e2c7c246389df0bbe48373ec403c9d3",
    "models/en-ru-uk.tzf.gz": "5215d4e6c90b9c119f1267862d83833ba5b6ea9c28c5df4ebefe4265e26f2f53",
    "models/silero_vad.onnx.gz": "4f4fd094f7d05a852d037c5c190c91fd2c0b87047f4f788da63ad7322e7fbc13",
}


def matches(path, digest):
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest() == digest


def verify(path, digest):
    if not matches(path, digest):
        raise ValueError(f"TinyASR SHA-256 mismatch for {path}")


def download(cache):
    import requests

    cache.mkdir(parents=True, exist_ok=True)
    for source, digest in FILES.items():
        target = cache / Path(source).name
        if target.is_file() and matches(target, digest):
            continue
        url = f"https://raw.githubusercontent.com/dkaraush/tinyasr/{REVISION}/{source}"
        with TemporaryDirectory(dir=cache) as tmp:
            path = Path(tmp) / target.name
            with requests.get(url, stream=True, timeout=90) as response, path.open("wb") as dest:
                response.raise_for_status()
                for chunk in response.iter_content(1024 * 1024):
                    dest.write(chunk)
            verify(path, digest)
            path.replace(target)


def transcribe(clips, cache, weights, sha256):
    filename = "models/en-ru-uk.tzf.gz"
    files = {cache / Path(name).name: digest for name, digest in FILES.items()}
    selected = cache / Path(filename).name
    if weights is not None:
        if sha256 == files.pop(selected):
            raise ValueError("expected fine-tuned weights, got baseline")
        selected = weights
        files[selected] = sha256
    for path, digest in files.items():
        if not path.is_file():
            raise FileNotFoundError(f"Missing {path}. Run python -m approaches.tinyasr.facade --download {cache}")
        verify(path, digest)
    runner = Path(__file__).with_name("decode.cjs")
    output = subprocess.check_output(["node", runner, cache, selected], input=clips.astype("<f4", copy=False).tobytes())
    return json.loads(output)
