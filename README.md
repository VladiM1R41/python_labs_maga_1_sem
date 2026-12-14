# Python. Лабораторные работы

**Траектория — Backend. Основной уровень.** Четыре лабораторные работы объединены в один сервис приёма и анализа учебных работ.

Студент отправляет работу через API. Сервис проверяет данные, сравнивает код с учебным корпусом и указывает в отчёте строки с совпадениями. Присланный код не запускается. Преподаватель изучает отчёт и принимает решение, а студент получает обратную связь. Само по себе сходство кода не доказывает нарушение.

## Лабораторные работы

| Работа | Документация | Исходники | Версия при сдаче |
|---|---|---|---|
| ЛР 1. Приём работ и расширяемые анализаторы | [Запуск](lab_1_info/README.md) · [Отчёт](lab_1_info/REPORT.md) · [Использование ИИ](lab_1_info/AI_USAGE.md) | [school_lab](src/lab_1/school_lab/) | [lab-1](https://github.com/VladiM1R41/python_labs_maga_1_sem/tree/lab-1) |
| ЛР 2. Анализ сходства и оценка качества | [Запуск](lab_2_info/README.md) · [Отчёт](lab_2_info/REPORT.md) · [Использование ИИ](lab_2_info/AI_USAGE.md) | [school_similarity](src/lab_2/school_similarity/) | [lab-2](https://github.com/VladiM1R41/python_labs_maga_1_sem/tree/lab-2) |
| ЛР 3. Конкурентная обработка и состояние системы | [Запуск](lab_3_info/README.md) · [Отчёт](lab_3_info/REPORT.md) · [Использование ИИ](lab_3_info/AI_USAGE.md) | [school_backend](src/lab_3/school_backend/) | [lab-3](https://github.com/VladiM1R41/python_labs_maga_1_sem/tree/lab-3) |
| ЛР 4. Надёжность и релиз | [Запуск](lab_4_info/README.md) · [Отчёт](lab_4_info/REPORT.md) · [Использование ИИ](lab_4_info/AI_USAGE.md) | [school_reliability](src/lab_4/school_reliability/) и [school_backend](src/lab_3/school_backend/) | [lab-4](https://github.com/VladiM1R41/python_labs_maga_1_sem/tree/lab-4) · [release-1.0](https://github.com/VladiM1R41/python_labs_maga_1_sem/tree/release-1.0) |

В текущей версии исходники сгруппированы по лабораторным в [src/](src/). Все работы используют общие [тесты](tests/), [учебные данные](data/) и [настройки сборки](pyproject.toml).

## Запуск всего сервиса

Для запуска нужны Docker с Compose v2 и доступ к сети при первой сборке. По [инструкции к ЛР 4](lab_4_info/README.md#запуск-в-docker) создайте `.env` и запустите API и PostgreSQL. Миграции применяются автоматически.

После запуска откройте Swagger UI и пройдите [сценарий от сдачи до обратной связи](lab_4_info/README.md#от-сдачи-до-обратной-связи). В инструкции есть готовый пример работы и ожидаемые ответы API.

## Установка и проверка

Для локальной разработки и тестов нужен **Python 3.12 или новее**. Выполняйте команды из корня репозитория. Если окружение `.venv` уже создано, пропустите команду `-m venv`. Эти команды запускают тесты без подключения к PostgreSQL.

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

Для полного набора тестов [подготовьте PostgreSQL](lab_4_info/README.md#автоматические-проверки) и добавьте `--postgres` к последней команде для своей системы.
