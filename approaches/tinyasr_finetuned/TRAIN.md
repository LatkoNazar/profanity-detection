# Running a local Zipformer adaptation

Run from the project root with the project Python environment active. Use a fresh directory for each dataset, plan and training run. The CPU plan writes Lhotse manifests and invokes the pinned launcher in dry-run mode. It does not load the GPU libraries or claim a trained model.

```sh
python -m approaches.tinyasr_finetuned.fetch
python -m approaches.tinyasr_finetuned.prepare --root data/corpus --manifest data/experiment/balanced/manifest.csv --limit 64 --output data/experiment/asr-001
python -m approaches.tinyasr_finetuned.train --dataset data/experiment/asr-001 --output runs/asr/plan1 --steps 2
```

Use the same frozen evaluation manifest throughout. Preparation excludes evaluation recordings and reserves dev sources. The launcher checks audio hashes, split hashes, source overlap, cumulative IDs and parent identity. Keep prepared audio in place because the cuts reference absolute paths. Lhotse requires two streams, so alternating rows form shards weighted by row count. A singleton is repeated in both streams. The trainer filters unknown tokens and transcripts that exceed frame capacity. Before starting the repeating sampler, execution checks that the pinned tokenizer and frame limits admit at least one training example. To include this check in a CPU plan, add `--check-tokenizer --python checkpoints/gpuenv/bin/python`. This requires SentencePiece and does not start GPU training.

Execution needs a matching Icefall checkout in checkpoints/icefall and a separate GPU interpreter with PyTorch, torchaudio, k2, Icefall dependencies and the packages in checkpoints/tinyasr/train/requirements.txt. The original en,ru,uk float32 weights are loaded at schedule step 1000. The default adds one step on GPU 0. Set the batch budget in seconds high enough for the longest full recording.

```sh
python -m approaches.tinyasr_finetuned.train --dataset data/experiment/asr-001 --output runs/asr/run1 --python checkpoints/gpuenv/bin/python --steps 2 --max-duration 32 --execute
```

Execution verifies the pinned files and copies the recipe into the run directory. The copy imports the missing os module, uses one training worker, hard-links best checkpoint aliases and permits pathlib.PosixPath metadata during weights-only reload. Use a local Linux filesystem supporting hard links. The original recipe remains untouched. MLflow records parameters, cut manifests, launch metadata and hashes in the tinyasr-adaptation experiment under runs/asr. Keep exp/epoch-1.pt alongside result.json for export or continuation. A short run tests the pipeline and cannot establish recognition quality.

For continuation, pass the previous **dataset** to preparation and the completed **run** to training. Only new training IDs enter this run. The dev set stays fixed. The upstream checkpoint converter restores weights at the previous end step and starts fresh optimizer state.

```sh
python -m approaches.tinyasr_finetuned.prepare --root data/corpus --manifest data/experiment/balanced/manifest.csv --parent data/experiment/asr-001 --output data/experiment/asr-002
python -m approaches.tinyasr_finetuned.train --dataset data/experiment/asr-002 --parent runs/asr/run1 --output runs/asr/run2 --python checkpoints/gpuenv/bin/python --steps 2 --execute
```
