# Навчання на CPU

Із кореня проєкту в Linux із Python 3.12 та активованим venv виконайте

```sh
python -m pip install -r requirements.txt
export STATE="$PWD/runs/balanced"
export MANIFEST="$PWD/data/experiment/balanced/manifest.csv"
```

Якщо працюєте у worktree, замість цих двох змінних задайте шляхи до спільних даних і стану основного репозиторію.

```sh
ROOT="$(git rev-parse --path-format=absolute --git-common-dir)/.."
export STATE="$ROOT/runs/balanced"
export MANIFEST="$ROOT/data/experiment/balanced/manifest.csv"
```

Перевірте вибірку, виконайте навчання та запустіть MLflow.

```sh
python -m modules.training.facade --manifest "$MANIFEST" --state "$STATE" --limit 64 --dry-run
python -m modules.training.facade --manifest "$MANIFEST" --state "$STATE" --limit 64 --epochs 5 --seed 42
mlflow ui --backend-store-uri "sqlite:///$STATE/mlflow.db" --host 127.0.0.1 --port 5000
```

Відкрийте [MLflow](http://127.0.0.1:5000) і виберіть експеримент `speech-pilot`. Поточну модель позначено тегом `champion=true`. Для кожної спроби в артефактах є ваги, ONNX, `snapshot.json` з усіма прикладами моделі та `report.json` з новими ID і результатами. Зберігайте весь каталог стану на тому самому шляху, бо MLflow використовує абсолютні адреси.

CSV містить `id,path,label,group,split`. ID — SHA-256 декодованого PCM int16 little-endian, шлях абсолютний або відносний до CSV, мітка 0 або 1, група — запис, вибірка — train або val. Скрипт перевіряє хеш аудіо під час читання обраних кліпів. Групи не перетинаються між вибірками. Для зміни фіксованої валідації або виправлення попередніх міток виберіть новий каталог стану.

Повторіть запуск із тим самим каталогом для донавчання. Модель бере ваги з `best.json`, запускає Adam заново й чергує класи, поки обидва доступні. Ліміт стосується лише нових прикладів train. Значення 0 бере всі доступні. Якщо нових ID немає, запуск завершується без запису експерименту. Прапорець `--fresh` починає з випадкових ваг і дозволяє повторне використання даних.

До порівняння входить уся val. Перемагає вищий F1, за рівності — менша бінарна крос-ентропія. Якщо кандидат програв, його додаткові приклади залишаються доступними для наступної спроби. Оцінки на автоматичних мітках характеризують класифікацію кліпів. Для оцінки затримки й хибних подій за годину потрібен окремий безперервний тест.

## ONNX

Модель містить обчислення log-mel спектрограми. Для одного кліпу mono 16 кГц подайте центральну секунду PCM, коротший сигнал доповніть нулями з обох боків. Невід’ємний логіт означає клас 1.

```python
import json
import os
from pathlib import Path

import numpy as np
import onnxruntime as ort
import soundfile as sf

state = Path(os.environ["STATE"])
run = json.loads((state / "best.json").read_text())["run_id"]
session = ort.InferenceSession(str(state / "runs" / run / "model.onnx"), providers=["CPUExecutionProvider"])
pcm, rate = sf.read("clip.wav", dtype="int16")
assert rate == 16000 and pcm.ndim == 1
start = max(0, (len(pcm) - 16000) // 2)
clip = pcm[start:start + 16000]
pad = 16000 - len(clip)
x = np.pad(clip.astype("float32") / 32768, (pad // 2, pad - pad // 2))
logit = session.run(None, {"pcm": x[None]})[0][0]
print(float(logit), int(logit >= 0))
```
