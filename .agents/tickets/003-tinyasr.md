---
status: in-progress
blocked_by: [002-approaches]
---
# TinyASR fine-tuning

Add approaches/tinyasr_finetuned/ for Zipformer en,ru,uk. Use full audio and transcripts, keep source-disjoint train, dev and frozen evaluation, allow small limits and explicit incremental lineage. Prepare pinned checkpoint and launch official trainer with bounded steps, CPU dry-run and MLflow. Export and compare only real trained weights with existing TinyASR. Preserve all previous models. Test the path locally, document GPU constraints and limits. No paid resources or external publishing.
