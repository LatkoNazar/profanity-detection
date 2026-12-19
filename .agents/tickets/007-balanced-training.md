---
id: "007-balanced-training"
title: "Balanced direct CTC with rotating negatives"
status: ready-for-agent
mode: afk
blocked_by: [006-direct-ctc]
spec: ".agents/specs/2026-12-19-direct-ctc.md"
---
# 007 — Повне навчання з ротацією фону
## Vertical Slice Behavior
Друга частина PRD від усіх тренувальних кандидатів до прогнозів та порівняння на фіксованих контрольних даних.
## Layers Touched
Маніфести, plan_epoch і train через фасад direct_ctc, Python-клієнт та звіти MLflow.
## Seam Tests & Acceptance Criteria
- [ ] Red → Green на фасаді, перевірки verify.sh.
- [ ] Усі N позитивів і N різних негативів за епоху, очікуємо 746 + 746. Без витоків і повторів до вичерпання пулу. Перевірити три епохи, відновлення за seed й перехід межі пулу.
- [ ] Повні фрази, слабкі мітки за PRD, незмінний контроль, метрики та прогнози окремо за якістю міток.
- [ ] Відтворюваний навчальний запуск, checkpoint та плани в MLflow без зміни champion чи старих серій.
