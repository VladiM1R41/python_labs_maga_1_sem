# ЛР 2. Анализ сходства и оценка качества

**Backend · основной уровень** · [Проект](../README.md) · [Отчёт](REPORT.md) · [Использование ИИ](AI_USAGE.md) · [Исходники](../src/lab_2/school_similarity/) · [Тесты](../tests/)

Пакет `school_similarity` ищет похожие решения одного задания у разных студентов. Он сравнивает тройки токенов Python, исключает разрешённые шаблоны и показывает совпавшие фрагменты с номерами строк. Код из сдач не выполняется. Сходство служит основанием для ручной проверки.

## Установка и проверка

Запускайте команды из [корня репозитория](../) с Python **3.12 или новее**. Проверьте версию первой командой. Если окружение `.venv` уже создано для ЛР 1, пропустите создание окружения и повторите установку пакета.

**Windows PowerShell**

```powershell
py -3 --version
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m pytest -q
```

**Linux и macOS**

```sh
python3 --version
python3 -m venv .venv
./.venv/bin/python -m pip install -e '.[dev]'
./.venv/bin/python -m pip check
./.venv/bin/python -m pytest -q
```

Далее `python` обозначает интерпретатор из `.venv`. Если окружение не активировано, замените `python` в командах на `.\.venv\Scripts\python.exe` в PowerShell или `./.venv/bin/python` в Linux и macOS.

## Поиск похожих работ

```sh
python -X utf8 -m school_similarity top-k --id lab2-001 --k 5
python -X utf8 -m school_similarity top-k --id lab2-001 --k 5 --method inverted_index
```

Первая команда выполняет полный перебор, вторая использует инвертированный индекс. Сравните массивы `matches` в выводе JSON. В обоих случаях первыми идут `lab2-002` (`score=1.0`) и `lab2-003` (`score=0.3`). Поле `comparisons` показывает число проверенных кандидатов, `undefined` — сколько из них не получили оценку.

Поиск охватывает весь корпус в рамках задания и исключает все версии работ автора запроса. В выдаче до пяти результатов с `score > 0` в порядке убывания сходства. При равенстве первым идёт меньший ID. Параметр `--threshold` управляет отметкой `review_required` и не меняет состав выдачи.

## Повторение экспериментов

Следующие команды сохраняют новые результаты в `.lab-check/repeat/`. **Без `--output` команды `evaluate`, `compare` и `benchmark` перезаписывают соответствующие файлы в [results/](results/).**

```sh
python -X utf8 -m school_similarity evaluate --output .lab-check/repeat
python -X utf8 -m school_similarity compare --threshold 0.30 --output .lab-check/repeat
python -X utf8 -m school_similarity benchmark --output .lab-check/repeat
```

| Команда | Что проверить | Сохранённый результат |
|---|---|---|
| `evaluate` | Порог подбирается на наборе настройки. На исходных данных ожидаются `threshold=0.3` и F1 = 0,625 на отложенных парах для обоих методов. | [evaluation.json](results/evaluation.json) |
| `compare` | 144 пары, по одной на строку. В `evidence` указаны совпадения, в `template_ranges` — исключённые строки. | [comparisons.jsonl](results/comparisons.jsonl) |
| `benchmark` | Время и пиковая память для 100, 1 000 и 5 000 синтетических сдач. Значения зависят от среды. | [benchmark.json](results/benchmark.json) и [profile.txt](results/profile.txt) |

При смене корпуса используйте в `compare` порог из нового запуска `evaluate`. В `compare` и `top-k` отметка `review_required` равна `true` при `score >= threshold`. Без порога или при неопределённой оценке она равна `null`.

## Входные данные

По умолчанию используется [data/lab_2/](../data/lab_2/). Каталог можно изменить через `--data`, файл настроек — через `--config`.

| Файлы | Назначение |
|---|---|
| [submissions.jsonl](../data/lab_2/submissions.jsonl) | 36 сдач в формате ЛР 1. Для сравнения используется поле `code`. |
| [assignments.json](../data/lab_2/assignments.json), [config.json](../data/lab_2/config.json) | Задания, разрешённые шаблоны и их версия. |
| [provenance.json](../data/lab_2/provenance.json), [splits.json](../data/lab_2/splits.json), [pairs.jsonl](../data/lab_2/pairs.jsonl) | Происхождение вариантов, разделение семейств и разметка пар. |

Для `evaluate` нужны все три файла разметки. При их наличии `compare` обрабатывает размеченные пары внутри каждой выборки. Если все три отсутствуют, команда сравнивает все допустимые пары. На данных ЛР 1 получится 65 пар, включая случаи с синтаксической ошибкой (`invalid_source`).

```sh
python -X utf8 -m school_similarity compare --data data --config data/lab_2/config.json --output .lab-check/lab1
```

## Проверка с новым шаблоном

В [config_defense.json](../data/lab_2/config_defense.json) для задания `vowels` к `import re` добавлена строка `def solve(text):`. Для своего примера добавьте блок в `extra_templates` по ключу задания и обновите `template_version`. Строки сопоставляются целиком с учётом пробелов.

```sh
python -X utf8 -m school_similarity evaluate --config data/lab_2/config_defense.json --output .lab-check/defense
python -X utf8 -m school_similarity compare --config data/lab_2/config_defense.json --threshold 0.30 --output .lab-check/defense
```

Сравните файлы в `.lab-check/repeat/` и `.lab-check/defense/`. В `evaluation.json` изменятся `report_version`, `test.index.config_hash` и `test.index.version`. В `comparisons.jsonl` найдите пару `lab2-019` и `lab2-031`. При фиксированном пороге 0,30 сходство снизится с 0,414 до 0,261, в `template_ranges` добавится строка 3 обеих работ, а сигнал ручной проверки исчезнет.
