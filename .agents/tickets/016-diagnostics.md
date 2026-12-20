---
id: "016-diagnostics"
title: "Діагностика CTC та повторне оцінювання E11–E13"
status: ready-for-agent
mode: afk
blocked_by: []
spec: ".agents/specs/2026-12-20-ctc-diagnostics.md"
---
# 016 — Діагностика CTC та повторне оцінювання E11–E13

## Vertical Slice Behavior & Layers Touched

Ваги й словники E11–E13 → shared/diagnostics/facade.py та approaches/subword_ctc → Python CLI → локальні MLflow, TensorBoard і звіт.

## Seam Tests & Acceptance Criteria

- [ ] Почати з невдалого інтеграційного тесту фасаду й CLI.
- [ ] Відтворити реальні прогнози E11–E13 на тих самих 64 кліпах 007. Звірити хеші й історичний CER. Показати token F1 та TER до детокенізації, CER, FP, FN і порожні прогнози за PRD.
- [ ] Через PyTorch hooks виміряти активації, ефективний ранг, CKA й градієнти. Порівняти норму фактичної зміни ваг за крок оптимізатора з нормою ваг до кроку. Перевірити нульові норми, маски та зняття hooks без зміни прогнозів.
- [ ] Порівняти часові абляції, включно з вилученням половини кадрів, з повним входом. Додати теплові карти CTC й атрибуцію Captum для конкретних помилок із зазначеною ціллю.
- [ ] Підтвердити виміри навчання окремою короткою пробою CUDA. Перевірити обидва журнали.
- [ ] Зберегти походження запусків за PRD, оновити README й docs/research/, пройти `./.agents/scripts/verify.sh --affected` і `./.agents/scripts/verify.sh --full`.
