# Донавчання TinyASR для української та російської

[Підготовка фраз](DATA.md) · [Навчання](TRAIN.md) · [Базовий TinyASR](../tinyasr/README.md)

## Архітектура

Беремо багатомовний Zipformer v9a en-ru-uk. Акустичний енкодер обробляє мовлення у шести послідовних стеках із коефіцієнтами зменшення частоти 1, 2, 4, 8, 4, 2. Декодер з LSTM враховує попередні токени. TDT поєднує акустичний і мовний контекст та прогнозує токен і тривалість кроку. Зберігаємо вихідні токенізатори SentencePiece та порядок мов.

Модель вчиться відтворювати повні фрази. Для порівняння подаємо обом моделям ті самі секундні кліпи. В обох випадках Node.js запускає TinyASR у WebAssembly із Silero VAD, мовами uk,ru та шириною променя 1. Словник дає мітку 1, якщо в тексті є слово категорії core. Збіги на межах кліпів можуть губитися. F1 тут вимірює виявлення лайки в кліпах. Для оцінки якості транскрипцій потрібні окремі еталонні тексти.

## Завантаження

З кореня проєкту виконайте

```sh
python -m approaches.tinyasr_finetuned.fetch
python -m approaches.tinyasr.facade --download runs/tinyasr
```

Перша команда завантажує з [TelegramMessenger/TinyASR](https://huggingface.co/TelegramMessenger/TinyASR/tree/444b8ff30da9237f4b0e9532bf483d158dde40cb) каталог train, маніфест та пакет float32 en-ru-uk у checkpoints/tinyasr. Повторний запуск перевіряє [SHA-256 файлів](internal/upstream.json) і замінює пошкоджені копії. Друга команда готує базові ваги й спільне середовище розпізнавання. Зберігайте дані, ваги та результати поза Git.

Далі [підготуйте дані](DATA.md) та [виконайте навчання](TRAIN.md). Для перевірки команди достатньо CPU. Для отримання навчених ваг потрібен запуск із CUDA.

## Середовище навчання

Перевірена конфігурація окремого середовища навчання використовує Python 3.12 та сумісні збірки для CUDA 12.4. Залиште основне середовище для запуску команд проєкту.

```text
torch==2.6.0+cu124
torchaudio==2.6.0+cu124
k2==1.24.4.dev20261124+cuda12.4.torch2.6.0
lhotse==1.32.1
```

Додаткові залежності встановіть у тому самому середовищі навчання.

```sh
.venv-asr/bin/python -m pip install tensorboard soundfile kaldialign pyyaml dill packaging MarkupSafe \
  kaldifst graphviz pypinyin jieba kaldi-native-fbank scipy numpy safetensors sentencepiece
```

## Експорт і порівняння

Укажіть каталог завершеного запуску в `--run` та Python середовища навчання в `--python`. Використовуйте лише власні довірені файли PyTorch. Приклад для каталогу runs/asr/batch01

```sh
python -m approaches.tinyasr_finetuned.export --run runs/asr/batch01 --python .venv-asr/bin/python
python -m approaches.compare --approaches tinyasr tinyasr_finetuned --limit 16
python -m approaches.compare --approaches tinyasr tinyasr_finetuned
```

Експорт звіряє SHA-256 та номер кроку з result.json, перевіряє тензори в exp/epoch-1.pt і відхиляє незмінені початкові ваги. Для виправлення відсутнього імпорту os команда створює тимчасову копію export_tzf.py. Офіційний export_tzf2.py записує TZF із блоком 16 кадрів та квантуванням `all=4g64,join=8,dec=8,embed=8`. Квантування може змінити якість розпізнавання.

Після перевірки на секунді тиші команда додає стиснені ваги в runs/tinyasr/finetuned та оновлює export.json. Попередні файли ваг залишаються. Ідентифікатор моделі містить SHA-256 стиснених ваг. Якщо файл відсутній або контрольна сума не збігається, розпізнавання завершується з помилкою. Без явного вибору підходів команда порівнює cnn і tinyasr. Порівняння в MLflow не змінює чемпіона навчання.
