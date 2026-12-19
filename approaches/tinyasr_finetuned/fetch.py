import argparse
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

REVISION = "444b8ff30da9237f4b0e9532bf483d158dde40cb"
FILES = json.loads((Path(__file__).parent / "internal/upstream.json").read_text())


def sha256(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def _verify(path, expected):
    if sha256(path) != expected:
        raise ValueError(f"TinyASR SHA-256 mismatch for {path}")


def verify(upstream):
    for name, expected in FILES.items():
        _verify(upstream / name, expected)


def download(upstream):
    import requests

    with requests.Session() as session:
        for name, expected in FILES.items():
            path = upstream / name
            if path.is_file() and sha256(path) == expected:
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            url = f"https://huggingface.co/TelegramMessenger/TinyASR/resolve/{REVISION}/{name}"
            with TemporaryDirectory(dir=path.parent) as folder:
                temp = Path(folder) / path.name
                with session.get(url, stream=True, timeout=120) as response, temp.open("wb") as output:
                    response.raise_for_status()
                    for chunk in response.iter_content(1024 * 1024):
                        output.write(chunk)
                _verify(temp, expected)
                temp.replace(path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--upstream", type=Path, default=Path("checkpoints/tinyasr"))
    download(parser.parse_args().upstream)
