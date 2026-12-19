---
id: "006-direct-ctc"
title: "Direct CTC on 32 real CPU clips"
status: done
mode: afk
blocked_by: []
spec: ".agents/specs/2026-12-19-direct-ctc.md"
---
# 006 — Пряме розпізнавання на CPU
## Vertical Slice Behavior
За першою частиною PRD навчити нову символьну CTC-голову на локальному TinyASR Zipformer і показати прогнози зі звуку після перезавантаження.
## Layers Touched
Локальні дані й checkpoint, approaches/direct_ctc/facade.py, Python-клієнт, README та MLflow. Без UI й мережі.
## Seam Tests & Acceptance Criteria
- [x] Red → Green на фасаді, перевірки verify.sh.
- [x] Фіксовані 16 узгоджених core і 16 фонових реальних фраз без витоків за PRD, жодних змін оригіналів.
- [x] Цілі з повторами, порожні цілі, AdamW, скінченний CTC loss, збереження та прогноз лише з повного PCM.
- [x] Локальний запуск CPU, час, втрати, точні послідовності після reload, мета 32/32 у межах бюджету. У разі невдачі діагностика до масштабування. Окремий MLflow run.
