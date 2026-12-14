# Продвинутый Python. Лабораторные работы

**Траектория — Backend.** В рамках курса развивается единая система приёма и анализа учебных работ. Она проверяет входные данные, распознаёт повторные сдачи и формирует отчёты с указанием строк исходного текста и кода. Код из сдач не запускается.

## Лабораторные работы

| Работа | Документация | Исходники | Версия при сдаче |
|---|---|---|---|
| ЛР 1. Приём работ и расширяемые анализаторы | [Запуск](lab_1_info/README.md) · [Отчёт](lab_1_info/REPORT.md) · [Использование ИИ](lab_1_info/AI_USAGE.md) | [school_lab](src/lab_1/school_lab/) | [lab-1](https://github.com/VladiM1R41/python_labs_maga_1_sem/tree/lab-1) |
| ЛР 2. Анализ сходства и оценка качества | [Запуск](lab_2_info/README.md) · [Отчёт](lab_2_info/REPORT.md) · [Использование ИИ](lab_2_info/AI_USAGE.md) | [school_similarity](src/lab_2/school_similarity/) | [lab-2](https://github.com/VladiM1R41/python_labs_maga_1_sem/tree/lab-2) |
| ЛР 3. Конкурентная обработка и состояние системы | [Запуск](lab_3_info/README.md) · [Отчёт](lab_3_info/REPORT.md) · [Использование ИИ](lab_3_info/AI_USAGE.md) | [school_backend](src/lab_3/school_backend/) | [lab-3](https://github.com/VladiM1R41/python_labs_maga_1_sem/tree/lab-3) |

Тег `lab-1` сохраняет структуру проекта на момент сдачи. В текущей версии исходники сгруппированы по лабораторным в [src/](src/). Все работы используют общие [тесты](tests/), [учебные данные](data/) и [настройки сборки](pyproject.toml).

## Установка и проверка

Требуется Python **3.12 или новее**. Выполняйте команды из корня репозитория. Первая команда показывает версию выбранного интерпретатора. Установка в режиме разработки позволяет менять исходники без переустановки пакета.

### Windows PowerShell

```powershell
py -3 --version
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev,backend]"
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m pytest -q
```

### Linux и macOS

```sh
python3 --version
python3 -m venv .venv
./.venv/bin/python -m pip install -e '.[dev,backend]'
./.venv/bin/python -m pip check
./.venv/bin/python -m pytest -q
```

Если окружение уже создано, пропустите команду `venv`. После изменения расположения пакетов повторите установку с `-e`. Команды запуска демонстрации и ожидаемые результаты приведены в [инструкции к ЛР 1](lab_1_info/README.md).

В ЛР 2 сервис использует проверку сдач из ЛР 1 и ранжирует решения по сходству фрагментов Python. [Инструкция к ЛР 2](lab_2_info/README.md) описывает поиск, оценку качества и повторение измерений.

В ЛР 3 анализаторы выполняются через очередь с ограничениями, а API на FastAPI сохраняет историю в PostgreSQL. Команды выше запускают тесты без подключения к БД. Для запуска сервера и полного набора тестов с `--postgres` следуйте [инструкции к ЛР 3](lab_3_info/README.md).
