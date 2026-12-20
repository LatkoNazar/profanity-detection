---
id: "009-v2-augmentation"
title: "E05 paired waveform augmentation"
status: ready-for-agent
mode: afk
blocked_by: [008-v2-baseline]
spec: ".agents/specs/2026-12-20-v2-augmentation.md"
---
# 009 — Парний експеримент E05
## Vertical Slice Behavior
Від відтворюваних перетворень повного аудіо через тренування E05 до MLflow та порівняння з E04 за PRD.
## Layers Touched
Локальний кеш, shared/audio/facade.py, approaches/direct_ctc/facade.py, клієнт Python та історія досліджень.
## Seam Tests & Acceptance Criteria
- [ ] Тести фасаду Red → Green, verify.sh, повторюваність, довжини, захист від кліпінгу та підміни кешу.
- [ ] Одна версія кожного оригіналу за епоху, баланс варіантів на обох класах, контроль незмінний. Порівняти плани, батчі й початкові ваги з E04.
- [ ] Малий тест, 5 епох локально, контрольні прогнози, метрики і checkpoints з окремим MLflow run.
- [ ] Додати порівняння на 5-й епосі та діагностику помилок за PRD до історії дослідження. Зберегти всі старі експерименти.
