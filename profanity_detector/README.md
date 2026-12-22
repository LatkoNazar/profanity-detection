# CPU streaming

Run these commands from the project root. Use the current checkout for the Python runtime and download the INT8 weights from the public V1 release.

```bash
python -m pip install 'numpy>=1.26,<3' 'onnxruntime>=1.18' huggingface_hub
hf download LatkoNazar/profanity-detector-uk-ru --include 'int8/*' --local-dir runs/v1
python -m profanity_detector --model runs/v1/int8 --low-latency --mic
```

The microphone uses ALSA `arecord`. For other sources replace `--mic` with `--file recording.wav` (requires FFmpeg) or `--stdin` (16 kHz mono signed 16-bit little-endian PCM). The CLI emits a JSON line per word. Omit `--low-latency` to use the original V1 streaming profile. For a single short recording use `--clip` instead of the streaming option.

```python
from profanity_detector import Detector

detector = Detector("runs/v1/int8", low_latency=True)
for word in detector.stream(chunks):
    print(word, flush=True)
```

Supply `chunks` as an iterable of mono 16 kHz float arrays in the range [-1, 1]. For live input feed up to `detector.block_samples` samples at a time. Larger chunks increase capture delay. Ending the iterable flushes pending words.

The experimental preset evaluates shorter windows more often. Its step size does not measure response time. Encoder alignment, waiting for a word to end and CPU time all contribute. Shorter context can change spelling, split words or miss events. Compare on the same audio before deploying.

| Setting | Default | Low latency |
| --- | ---: | ---: |
| First evaluation | 640 ms | 480 ms |
| Step | 320 ms | 120 ms |
| Maximum recorded history | 3.84 s | 1.44 s |
| Appended silence per inference | 0 ms | 320 ms |
| Blank frames to finish a word | 6 | 2 |
| ONNX Runtime intra-op threads | 1 | 2 |

Both modes hold back six 40 ms encoder frames on each regular evaluation. The fast profile uses silence as provisional context so it can decode closer to the newest audio. The cursor never advances beyond frames containing recorded samples, including on flush. The weights and detection threshold stay the same.
