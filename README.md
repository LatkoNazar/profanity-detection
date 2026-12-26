**English | [Українська](README.uk.md)**

# Real-time profanity detection in Ukrainian and Russian speech · V1

[Watch the speech demo and explore the CPU guide](https://latkonazar.github.io/profanity-detection/)

This ONNX model runs locally on a CPU and detects swear words in Ukrainian, Russian and mixed Ukrainian–Russian speech (Surzhyk). It returns each detected word in order, including repeats, without transcribing the whole conversation. Use these events to display words under a video or update a counter.

**Explicit language.** The 20.4-second demo includes sound. [Download 720p](https://github.com/LatkoNazar/profanity-detection/releases/download/v1/demo-en.mp4) · [Download 1080p](https://github.com/LatkoNazar/profanity-detection/releases/download/v1/promo-en-1080p.mp4) · [Audio credits](#audio-credits)

https://github.com/user-attachments/assets/0f134121-a0fa-48c2-9f02-4e27f198ac8b

[Research paper](docs/paper.md) · [Model on Hugging Face](https://huggingface.co/LatkoNazar/profanity-detector-uk-ru) · [Audio and labels](https://huggingface.co/datasets/LatkoNazar/profanity-speech-uk-ru) · [Run on CPU](#run-on-cpu)

On 4,671 clips, the INT8 model achieved **97.37% presence F1** and **55.58% exact word F1**. In a separate streaming test the median latency across 13 detected events was **429 ms**. [Evaluation and limitations](#evaluation-and-limitations)

We played five gaming excerpts as a single stream on a CPU with `--low-latency`. Each of the six words appears on the first video frame after the detector emits it. The delays in the demo (426–572 ms) are approximate because we marked word endings by ear. We added sound effects after inference.

## Run on CPU

From the repository root, create a Python 3.12 environment and download the INT8 model from Hugging Face. The weights take about 63 MB. Install FFmpeg to read media files and `arecord` from `alsa-utils` for Linux microphone input.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install 'numpy>=1.26,<3' 'onnxruntime>=1.18' huggingface_hub
hf download LatkoNazar/profanity-detector-uk-ru --include 'int8/*' --local-dir runs/v1
MODEL=runs/v1/int8
```

To reproduce the demo, use this repository's code with the INT8 weights. The original V1 package on Hugging Face predates the `--low-latency` flag. Pick one command and substitute your input path where needed.

```bash
python -m profanity_detector --model "$MODEL" --mic --low-latency
python -m profanity_detector --model "$MODEL" --file video.mp4 --low-latency
python -m profanity_detector --model "$MODEL" --file sample.wav --clip
```

`--clip` returns an array of words for a single recording up to 30 seconds long. Streaming prints one JSON line per word, such as `{"word": "блядь"}`. A stream without detections prints nothing. Only `--mic` opens the microphone. Ctrl+C stops capture and can cut off the last word. The program does not store audio. For external input, send 16 kHz mono signed 16-bit little-endian PCM.

```bash
ffmpeg -v error -i sample.wav -ac 1 -ar 16000 -f s16le - | python -m profanity_detector --model "$MODEL" --stdin --low-latency
```

```python
import numpy as np
from profanity_detector import Detector

detector = Detector("runs/v1/int8", low_latency=True)
with open("audio.s16le", "rb") as f:
    chunks = (np.frombuffer(block, dtype="<i2") / 32768 for block in iter(lambda: f.read(3200), b""))
    for word in detector.stream(chunks):
        print(word, flush=True)
```

`Detector.clip(audio)` accepts a one-dimensional array of samples in the range −1 to 1. For streaming, pass an iterator of consecutive arrays. The detector flushes pending output when the iterator ends. Override the default presence threshold of 0.855 with `--threshold` or `Detector(path, threshold=0.855)`.

## Evaluation and limitations

**Clips.** The model can recognize the presence of profanity and still get the word form wrong. The decoder vocabulary contains 995 forms. The [model card](https://huggingface.co/LatkoNazar/profanity-detector-uk-ru#evaluation-and-limitations) describes the evaluation and compares FP32 and INT8.

**Streaming.** On a 66-second replay with 14 target clips and 14 neutral clips, `--low-latency` matched 13 of 14 events with no extra detections. Nine words matched exactly. The approximate delay from word end to output was 429 ms at the median and 631 ms at the 95th percentile. Nine of the 13 outputs arrived within 500 ms. This sample is too small to guarantee latency or estimate hourly false alarms.

### How we labeled the audio

We used existing transcripts for YODAS recordings. For separately collected videos, **Whisper Large V3** and **Large V3 Turbo** produced transcripts. During text annotation, GPT Luna proposed target words and GPT Astra 6.3 (`gpt-6.3-astra`) reviewed the proposed words, their order and repetitions.

**What did listening change?** In v4.1, Astra received both audio and provisional labels. The word list changed for 1,401 of the 4,737 retained positive clips. During the next listening review, agents revised the labels for 400 of the 1,475 clips added to v5. For example, one transcript masked two words. Listening changed `["нахуй"]` to `["блять", "нахуй", "блять"]`.

Some background clips passed only automated filters. The [paper](docs/paper.md#annotation-and-audio-review) explains how we set uncertain examples aside and checked clip boundaries. Running the CPU detector requires neither Whisper nor GPT.

The public V1 dataset includes 27,594 labeled recordings. We also trained on audio with unconfirmed redistribution rights and excluded it from the release.

### How streaming works

The TinyASR Zipformer encoder maps audio to a sequence of vectors. A temporal convolution combines neighboring frames. One output estimates the probability of profanity, while the other predicts characters for the CTC decoder. The detector skips full conversation transcription.

| Setting | Standard | `--low-latency` |
|---|---:|---:|
| Audio before first inference | 640 ms | 480 ms |
| Processing step | 320 ms | 120 ms |
| Maximum recorded audio per window | 3.84 s | 1.44 s |
| Blank CTC frames to close a word | 6 | 2 |

The model recomputes features at each step. The standard profile holds back six 40 ms frames. Low latency pads the right edge with 320 ms of silence to assess the latest sounds sooner. The decoder uses only frames within the recorded duration. Both profiles also finish decoding after 150 frames or at end of stream.

The presence threshold applies to the maximum score in the moving window. The constrained beam search starts at width 16 and retries at width 32 only if no valid completion remains. Window boundaries and context can affect counts and spelling. In a continuous replay of v5 clips 535, 184 and 730 the detector missed one of five repetitions in clip 184, although it returned all five in isolation. The 800 ms target and clip metrics still need verification on live microphone input.

[PROJECT.md](PROJECT.md) describes the streaming goals, vocabulary and early experiments.

## Earlier approaches

| Module | Method | What to try |
|---|---|---|
| [CNN](approaches/cnn/README.md) | Estimate profanity presence in the central second of audio | Train from scratch, update with new IDs, export to ONNX and predict on CPU |
| [TinyASR and dictionary](approaches/tinyasr/README.md) | Transcribe speech and look up target words | Run a pretrained model and inspect omissions |
| [TinyASR fine-tuning](approaches/tinyasr_finetuned/README.md) | Adapt Zipformer using full utterances and transcripts | Prepare and validate commands on CPU, train on CUDA, export and compare with the baseline |

The [comparison command](approaches/README.md) feeds identical clips to the selected models. The shared metric measures whether each clip contains profanity. It ignores spelling.

### Historical lab notes in Ukrainian

Start with the [experiment log](docs/research/README.md). For data decisions, see [annotation](docs/research/annotation.md) and [label repairs](docs/research/dataset-v3-1.md). For model behavior, see [diagnostics](docs/research/diagnostics.md) and [layer probes](docs/research/probes.md).

## Experiment setup

On Linux, install Python 3.12, Node.js for TinyASR and optionally `arecord` for microphone capture. Keep weights, audio and the MLflow database outside Git.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m approaches.tinyasr.facade --download runs/tinyasr
```

For an existing environment, run `source .venv/bin/activate`. On a new machine, [prepare the data](modules/corpus/README.md) and [train the CNN](modules/training/README.md), or transfer a saved checkpoint. Training limits the number of new examples. Comparison limits the number of control clips separately.

## Extending the project

- **New architectures and recognition methods** get a directory in `approaches/` with a `facade.py`, implementation and README. Document inputs, outputs, architecture, weights, invocation, limitations and a test.
- **Hyperparameter changes** such as learning rate or batch size belong in separate MLflow runs.
- **Shared utilities** expose public interfaces for [audio](shared/audio/facade.py), [tracking](shared/tracking/facade.py) and [training](shared/training/facade.py).
- **New ideas** start in the [project plan](PROJECT.md). Further experiments include Zipformer fine-tuning, keyword spotting and distillation.

## Audio credits

The demo uses Ukrainian gaming excerpts from [Profanity Speech UK-RU V1 by Nazar Latko](https://huggingface.co/datasets/LatkoNazar/profanity-speech-uk-ru/blob/main/ATTRIBUTION.md), via [Speech-UK](https://huggingface.co/datasets/speech-uk/yodas-tinyasr-50h) and [ESPnet YODAS 3.1](https://huggingface.co/datasets/espnet/yodas3.1). The original authors retain rights to their recordings ([CC BY 3.0](https://creativecommons.org/licenses/by/3.0/)). The labels and audio edit are available under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Use of the recordings implies no endorsement.

We trimmed the first recording, adjusted levels, faded clip edges and joined the excerpts with short pauses. The detector received 16.792 seconds of continuous 16 kHz PCM in 20 ms blocks. The demo preserves the detector's original spelling.

<details>
<summary>Clip IDs in playback order</summary>

- `0c5f2e91fd7be04321a4dd3a9abd88eb_00239089_00242040`
- `0c5f2e91fd7be04321a4dd3a9abd88eb_02448650_02451200`
- `856119caf328b1af8cac67a222c3edc2_30543130_30547958`
- `856119caf328b1af8cac67a222c3edc2_00298130_00300440`
- `0c5f2e91fd7be04321a4dd3a9abd88eb_02438410_02440069`

</details>
