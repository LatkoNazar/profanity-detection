---
status: in-progress
blocked_by: [003-tinyasr]
---
# TinyASR GPU batch tuning

Add an opt-in bounded CLI to benchmark real training batches with configurable audio seconds and loader workers. Default to a 2 GiB reserve on 24 GiB cards. Synchronize CUDA, measure actual audio seconds per second after warmup and peak memory, isolate probes and recover from OOM. Pick the fastest safe configuration, write a machine-readable report and MLflow telemetry and allow training directly from that selection with the same initial weights and dataset. No probe may become the parent or champion. Keep current fixed mode, CPU planning and data lineage. Test without a paid machine, document limitations and how to run on the next Vast.ai rental. No rental, external publishing or changes to stored weights.
