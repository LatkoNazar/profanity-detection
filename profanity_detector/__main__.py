import argparse
import json
import subprocess
import sys
from contextlib import contextmanager

import numpy as np

from . import Detector


@contextmanager
def source(args):
    if args.stdin:
        yield sys.stdin.buffer
        return
    if args.mic:
        command = ["arecord", "-q", "-t", "raw", "-c", "1", "-r", "16000", "-f", "S16_LE"]
    else:
        command = ["ffmpeg", "-nostdin", "-v", "error", "-i", args.file,
                   "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "pipe:1"]
    with subprocess.Popen(command, stdout=subprocess.PIPE) as process:
        try:
            yield process.stdout
            if process.wait():
                raise RuntimeError(f"{command[0]} failed")
        finally:
            if process.poll() is None:
                process.terminate()


def chunks(stream, block_samples):
    while block := stream.read(block_samples * 2):
        if len(block) % 2:
            raise ValueError("Truncated PCM sample")
        yield np.frombuffer(block, dtype="<i2").astype("f") / 32768


def main():
    parser = argparse.ArgumentParser(description="Direct profanity extraction, one JSON event per word")
    parser.add_argument("--model", required=True)
    parser.add_argument("--threshold", type=float)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--low-latency", action="store_true", help="Use shorter streaming windows")
    mode.add_argument("--clip", action="store_true", help="Decode one short clip as a JSON list")
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--stdin", action="store_true", help="Raw 16 kHz mono signed 16-bit LE PCM")
    inputs.add_argument("--mic", action="store_true", help="Default ALSA microphone (arecord)")
    inputs.add_argument("--file", help="Audio or video input for ffmpeg")
    args = parser.parse_args()
    if args.clip and args.mic:
        parser.error("Use --mic in streaming mode")
    try:
        detector = Detector(args.model, threshold=args.threshold, low_latency=args.low_latency)
        with source(args) as stream:
            if args.clip:
                clip = np.frombuffer(stream.read(16000 * 2 * 30 + 2), dtype="<i2")
                if len(clip) > 16000 * 30:
                    raise ValueError("Clip exceeds 30 seconds. Remove --clip to stream.")
                print(json.dumps(detector.clip(clip.astype("f") / 32768), ensure_ascii=False))
            else:
                for word in detector.stream(chunks(stream, detector.block_samples)):
                    print(json.dumps({"word": word}, ensure_ascii=False), flush=True)
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, RuntimeError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    sys.exit(main())
