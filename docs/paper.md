**English | [Українська](paper.uk.md)**

# Direct profanity extraction from Ukrainian and Russian speech

**Nazar Latko** · Technical report · V1

[Model and inference code](https://huggingface.co/LatkoNazar/profanity-detector-uk-ru) · [Public dataset](https://huggingface.co/datasets/LatkoNazar/profanity-speech-uk-ru) · [Experiment log in Ukrainian](research/README.md) · [Run the demo](../README.md)

## Abstract

Can a CPU detector pick out repeated swear words in conversational speech while ignoring the rest of the sentence? We trained a character recognizer and a presence classifier on top of a frozen speech encoder. On 4,671 grouped validation clips, the 63.42 MB INT8 graph achieved **97.37% clip presence F1** and **55.58% exact word F1**. This gap matters for deployment. Detecting that a clip contains profanity is substantially easier than spelling every occurrence. On a separate 66-second replay assembled from validation clips, an experimental streaming configuration matched 13 of 14 events by time, reproduced nine forms exactly and delivered nine events within 500 ms. These measurements describe development data. Long-form false alarm rates and performance on unseen speakers remain open questions.

## 1. Task and motivation

For an utterance such as “Та нахуй, я ж уже казав, нахуй”, the target is `["нахуй", "нахуй"]`. For ordinary speech the target is `[]`. The detector preserves surface forms and order. It emits neither a full transcript nor a speaker identity. A downstream counter can increment once per output.

Our [early pilot](research/README.md) compared a log-Mel CNN and a speech recognizer followed by a dictionary lookup. On 168 one-second windows balanced within recordings, the unadapted TinyASR pipeline reached 78.6% presence F1. The CNN averaged 36.31% with AdamW over five starts. TinyASR had helped select and center the examples, which favored the recognizer. Further adaptation produced 93.4% F1 with five false positives in one run and 92.4% with one in another. The pilot suggested that a pretrained speech representation was useful, but its binary labels could not evaluate repeated words.

We next trained decoders to output only the target words. On the historical 007 control with 64 clips and 41 labeled occurrences, a two-layer Transformer decoder produced 15 exact matches in 33 outputs (40.54% word F1, E035). A multilingual Whisper Tiny decoder produced 10 in 17 outputs (34.48%, E036). Both used ten training epochs. Whisper had a frozen encoder, a fixed Russian prompt and shortened audio contexts. This comparison does not establish how an unrestricted Whisper transcription pipeline would perform. The labels and evaluation population changed before the V1 experiments, so we report these early results separately.

## 2. Speech data and supervision

### Annotation and audio review

**Transcription.** We used the transcripts supplied with YODAS-derived recordings. For separately collected conversational videos we used Whisper large-v3 and large-v3-turbo. In the [18-video batch](research/annotation.md), Turbo supplied 472 chunks and large-v3 supplied 204. An eight-second grid assigned each subtitle or recognized word to a window by its midpoint. A boundary could thus leave the word in the text but only part of its sound in the clip.

**Text review.** GPT Luna (`gpt-6-luna`) proposed spans in subtitles and ASR transcripts. GPT Astra 6.3 (`gpt-6.3-astra`) could see those proposals and revise the category or reject the match. We kept explicit profanity and coarse derivatives as targets. We tracked insults, mild language, masking and uncertainty separately. We preserved order and repetitions without counting the same occurrence twice across parallel transcripts. The two passes shared evidence, so agreement cannot establish annotation accuracy.

**Listening review.** For v4.1, we supplied Astra with batches of audio clips separated by 250 ms of silence and a cue sheet with clip IDs, offsets and provisional labels. The agent listened to each clip, confirmed the sequence or supplied a complete replacement, and flagged indistinct speech. This step let us check missing repetitions and whether a whole word was audible inside the clip. The target for training remained an ordered list of words for each clip. The deployed detector needs neither Whisper nor the annotation agents.

| Audit | Evidence and decision | Example |
|---|---|---|
| [v3.1](research/dataset-v3-1.md) | Text review changed 804 original labels beyond case alone. | In 007 clip 17073, “хуй знает” contributed only `["хуй"]`. |
| v4.1 | Of 5,743 candidate positives reviewed against audio, 4,737 were retained, 806 were uncertain and 200 had no core target. | Of the retained clips, 1,401 had a different word sequence after listening review. |
| v5 additions (E073) | Agents listened to 1,755 candidates and 128 additional flagged clips. Of 1,475 accepted clips, 400 had a different sequence from the text proposal. We held out 370 uncertain clips and 38 with potential acoustic overlap. | In extra clip 907, two masked words became audible targets. The sequence changed from `["нахуй"]` to `["блять", "нахуй", "блять"]`. In clip 44, five instances of “блядь” became six. |

These internal revision counts measure changes to selected examples. We lack an independent estimate of label accuracy. Some background examples passed automated filters without listening review. Missing annotations can turn real profanity into a training negative.

**Boundary audit (E081).** After examining detection errors, we revisited 49 positive clips rejected by the presence head. We kept 44 and flagged five for a separate sensitivity analysis. For example, clip 03 began with only “...альник” from the target “їбальник”. The main comparison below still includes all 4,671 validation clips, including these five.

### Evaluation splits

For the internal v5 experiment E076, we kept recording groups and detected acoustic components together. Training and validation shared no clip IDs, PCM hashes, recording groups or detected components. A speaker can still appear in different recordings.

| Research split | Clips | Positive clips | Hours |
|---|---:|---:|---:|
| Train | 18,670 | 4,969 | 31.36 |
| Validation | 4,671 | 1,243 | 7.75 |

Of 13,701 background training examples, 10,802 had weak negative labels. Validation contained 2,045 target occurrences. We used validation to select the checkpoint and threshold. We kept 10,685 additional control clips out of training, although earlier experiments had already consulted these controls.

**Public V1 is a subset.** The [release](https://huggingface.co/datasets/LatkoNazar/profanity-speech-uk-ru/tree/8cfa3a284545f056dcb036fbeae7eb328d5913ba) includes 27,594 YODAS-derived clips across training, validation and both controls. Its 34.89 hours contain 642 marked positive clips and 855 occurrences. We excluded 6,432 other clips because redistribution rights were unconfirmed. The public validation split has 3,383 clips and only 116 marked positives. Its class balance differs sharply from the table above.

## 3. Model and training

```mermaid
flowchart TD
    A["16 kHz mono speech"] --> B["80 log-Mel bands"]
    B --> C["Frozen TinyASR Zipformer"]
    C --> D["512 to 256 projection and residual causal convolution"]
    D --> E["62 CTC logits per frame"]
    D --> F["One presence logit per frame"]
    E --> G["Constrained prefix beam search"]
    F --> H["Maximum sigmoid score at least 0.855"]
    H --> I["Emit accepted words in order"]
    G --> I
```

The encoder comes from [TinyASR en-ru-uk](https://huggingface.co/TelegramMessenger/TinyASR/tree/444b8ff30da9237f4b0e9532bf483d158dde40cb). The head uses a width-five depthwise convolution. Connectionist temporal classification (CTC) sums over alignments of the ordered target characters, with spaces between words and an empty target for background. A second output supplies a binary signal for the presence of profanity. The training objective was

$$
L = L_{\mathrm{CTC}} + 0.5 L_{\mathrm{binary\ cross\ entropy}}.
$$

E077 initialized the head from scratch with seed 42 and reused frozen features. Each epoch shuffled all 18,670 clips once, with batches of four and a final batch of two. We used FP32, AdamW, learning rate 0.001, weight decay 0.01 and no audio augmentation. Of 14 checkpoints, **epoch 5** was selected using beam decoding on validation. The optimizer state reset at epoch 11 therefore had no effect on the released weights.

The [decoder](../profanity_detector/internal/beam.py) restricts beam search to 995 forms found in training. Of 311 distinct validation forms, 112 were absent from that vocabulary. Those forms cannot be reproduced exactly under the constraint. Their share of distinct forms cannot be used to estimate the fraction of missed occurrences.

## 4. Scoring

**Presence F1** treats each clip as positive if it contains at least one word. For word-level scores we sum credit across clips, double it and divide by the total number of reference plus predicted words.

| Score | Credit within each clip |
|---|---|
| Count F1 | Smaller of the two word counts. This upper bound ignores spelling and timing. |
| Exact word F1 | Length of the longest common subsequence of identical words. |
| Paired soft F1 | First maximize the number of order-preserving pairs, then maximize summed character similarity among those alignments. |

Character similarity equals one minus Levenshtein distance divided by the longer word length. For example, a single output `блят` against `блять` earns one count match, 0.8 soft credit and zero exact matches. An unrelated word could still receive a count match. Only the timed replay below checks temporal correspondence.

## 5. Offline results

E083 compared both [V1 graphs](https://huggingface.co/LatkoNazar/profanity-detector-uk-ru/tree/1fcc54e53c387d320e57f608972100e4cffd2c09) on identical PCM slices from all 4,671 validation clips. Both used the same frontend, decoder and fixed threshold. INT8 applies dynamic quantization to matrix multiplications.

| Metric | FP32 | INT8 |
|---|---:|---:|
| Graph size | 230.20 MB | 63.42 MB |
| Presence precision | 99.50% | 99.41% |
| Presence recall | 95.74% | 95.41% |
| Presence F1 | 97.58% | 97.37% |
| Count F1 upper bound | 94.37% | 94.31% |
| Paired soft F1 | 82.96% | 83.12% |
| Exact word F1 | 54.73% | 55.58% |
| False words per negative hour | 1.14 | 1.33 |

Quantization changed 125 output lists, including 22 changes in length and seven changes in clip presence. A paired bootstrap with 5,000 resamples of 252 validation components gave a 95% percentile interval of −0.44 to 0.00 percentage points for the change in presence F1 and −0.09 to +0.50 for soft F1. These intervals describe sampling variation within this validation set. Neither graph met the target of at most one false word per hour on negative clips. FP32 emitted six and INT8 seven over 5.27 negative hours.

### What went wrong when the detector returned nothing?

We replayed the same E077 logits to separate search failures from threshold failures.

- **Search exhaustion (E078–E079).** Of 1,208 validation clips above or at the threshold, 17 initially returned no words. Retrying only exhausted beams restored predictions on five positive clips, recovering 11 of 13 occurrences by count. Twelve empty results remained. We found no exhausted searches on the additional controls to independently test this fix.
- **Presence threshold (E080).** After the retry, 53 positive validation clips still yielded nothing. Removing the gate recovered a word on 15 of them but added nine false-positive clips. Only three recovered lists matched the complete reference. We retained 0.855 for both graphs.

## 6. Streaming on CPU

The [runtime](../profanity_detector/internal/runtime.py) reprocesses overlapping windows. It collects CTC output until a run of blank predictions signals an endpoint. The experimental profile adds zero-valued samples to the right of the window, then caps the committed frame range at the duration of recorded speech. This approximation can change the recognized ending.

| Setting | Standard | Low latency |
|---|---:|---:|
| Hop | 320 ms | 120 ms |
| Rolling speech history | 3.84 s | 1.44 s |
| Right zero padding per window | 0 ms | 320 ms |
| Blank frames to close a word | 6 | 2 |
| ONNX intra-op threads in shipped profile | 1 | 2 |

We alternated 14 single-target and 14 unmarked public validation clips in a 66.059-second stream. We selected short clips with a unique matching timestamp for each target and checked word endings by ear. An output matched the nearest reference end if it fell between 300 ms early and 1,750 ms late, with each reference used once. This permissive rule counts timing matches independently of spelling. We used the same stream during tuning.

| INT8 replay | Timed matches | Exact forms | Extra outputs | Median lag | P95 lag |
|---|---:|---:|---:|---:|---:|
| Standard, estimated | 13/14 | 10 | 1 | 1,018 ms | 1,314 ms |
| Short window, estimated | 13/14 | 9 | 0 | 440 ms | 638 ms |
| Low latency, paced | 13/14 | 9 | 0 | 429 ms | 631 ms |

The first two rows used one thread and unpaced audio. We added the last block's processing cost to the amount of audio consumed past each word end. That estimate omits scheduling and backlog. For the last row we fed 20 ms blocks at real time to the two-thread CLI and timed stdout arrivals. The timer started one second after process launch. It excludes microphone capture. We measured delay only for the 13 matches. Nine arrived within 500 ms and all 13 within 800 ms. The missed reference occurred in windy speech. A one-blank variant split one occurrence into two outputs, motivating the two-blank rule.

This short replay cannot establish a population p95. The six-word promotional recording is a separate curated demonstration. Its approximate delays range from 426 to 572 ms and include the time spent waiting for more audio.

## 7. Reproduction and remaining work

Use the [repository instructions](../README.md) with the [published weights and export sources](https://huggingface.co/LatkoNazar/profanity-detector-uk-ru/tree/1fcc54e53c387d320e57f608972100e4cffd2c09/source). For the accelerated path, run this GitHub checkout with `--low-latency`. The original Hub runtime predates that flag. The [experiment index](research/provenance.jsonl) records early artifact hashes. Reproducing the full training run and grouped scores requires the non-distributed recordings.

<details>
<summary>Replay manifest for the 66-second CPU experiment</summary>

Select the following pairs by `source_id` from the pinned public validation split. Start with 400 ms of silence. Append each target clip followed by its unmarked partner, inserting 200 ms of silence after **each** clip. Add one final second of silence. Use 16 kHz mono PCM without rescaling clip levels. The last column gives the approximate target end from the beginning of the stream.

| Target ID | Unmarked ID | End (s) |
|---|---|---:|
| `c31b8d1702fc4c321d56e33622252fd5_04232210_04233930` | `73bf6e6dd2f6484ace3ff262eca0ca61_02213969_02215519` | 1.59 |
| `c31b8d1702fc4c321d56e33622252fd5_02923830_02925580` | `7f5dd39a51292a10d60f22c04d79e5d0_00007610_00009940` | 4.61 |
| `b1d8427d5d4b3227ac782b75387e6ce4_00900170_00901620` | `8deedece6cac33f9bd053ef66fe677b1_00692689_00694209` | 9.89 |
| `c31b8d1702fc4c321d56e33622252fd5_02986130_02989350` | `6d8fa0af0ce77ce37afbc477723d28f0_00983249_00985179` | 12.80 |
| `b1d8427d5d4b3227ac782b75387e6ce4_00329769_00331489` | `efdd357c8b0178950afbca293cc06ff6_01842730_01845880` | 18.42 |
| `b1d8427d5d4b3227ac782b75387e6ce4_00873330_00875940` | `3be70073cab3a1de0c5ab28e322d671d_00580470_00582630` | 25.11 |
| `7af1f8fbca601ca8459008216696bb17_01947690_01949430` | `36d287429463af596bc97f62354431f2_00729590_00731310` | 29.22 |
| `b1d8427d5d4b3227ac782b75387e6ce4_03030850_03033420` | `b1d8427d5d4b3227ac782b75387e6ce4_02801050_02803099` | 34.29 |
| `c31b8d1702fc4c321d56e33622252fd5_00629610_00631100` | `49f337ccad2b092ac3db85922d46e0bb_03129890_03131770` | 38.17 |
| `b1d8427d5d4b3227ac782b75387e6ce4_01599009_01601940` | `d15df206882bbd6996ee6655fd86bae3_00053400_00054670` | 42.10 |
| `c31b8d1702fc4c321d56e33622252fd5_03203730_03206119` | `67c14d325c9c7519df7a6b2a641f0220_09008570_09011770` | 47.41 |
| `b1d8427d5d4b3227ac782b75387e6ce4_02330330_02332220` | `d2dc5a8e4197e1c025dcbf99a6a07ca9_00216200_00218550` | 52.87 |
| `b1d8427d5d4b3227ac782b75387e6ce4_00319250_00321819` | `762e4ca1f2fd14863fac83e78f1089ad_01560330_01563070` | 57.58 |
| `c31b8d1702fc4c321d56e33622252fd5_02989910_02991460` | `404a79d49d2f7d69cfac14b341fb6f71_01623649_01625260` | 62.78 |

</details>

The next evaluation should use continuous speech from unseen speakers, independently annotated word boundaries and long negative recordings. The largest unresolved lexical question is how to recognize unseen inflections without increasing false alarms. A direct comparison of constrained decoding and open character decoding on those forms would isolate the vocabulary cost.
