---
id: "008-v2-baseline"
title: "E04 Dataset v2 baseline and reproducible history"
status: done
mode: afk
blocked_by: []
spec: ".agents/specs/2026-12-20-v2-augmentation.md"
---
# 008 — Контрольний запуск E04
## Vertical Slice Behavior
Від локальних даних v2 до п’яти епох без аугментації, checkpoint, відтворення й MLflow за PRD. Зберегти всю попередню історію, задокументувати шлях від ідей до агентської розмітки та E04.
## Layers Touched
Локальні незмінні джерела, approaches/direct_ctc/facade.py, Python CLI та MLflow. Без UI та зовнішніх сервісів.
## Seam Tests & Acceptance Criteria
- [x] Тести фасаду Red → Green, verify.sh. Сумісність 006/007.
- [x] 3276 + 3276 кожну епоху, 16380 різних фонових, захищені групи, 64 незмінних контрольних. Хеші й відтворюваний план, прапорці ризику меж, усі потрібні літери.
- [x] CPU-проба, локальний E04 з вимірюваннями часу й диска, greedy і словниковий beam 16, збереження метрик, моделей і прогнозів кожної епохи. Попередні артефакти та champion без змін.
- [x] Версіонована історія дослідження з методикою Luna/Astra, обмеженнями та походженням даних. Без медіа чи секретів у Git.
