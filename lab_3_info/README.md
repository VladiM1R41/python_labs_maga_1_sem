# ЛР 3. Конкурентная обработка и состояние системы

**Backend · основной уровень** · [Отчёт](REPORT.md) · [Использование ИИ](AI_USAGE.md)

Сервис принимает студенческие работы, ставит анализ в очередь и сохраняет результаты в PostgreSQL. Присланный код обрабатывается как текст. Доступны `length` и `template` из ЛР 1, а для заданий `squares` и `vowels` также `similarity` из ЛР 2.

## Установка и проверка без БД

Требуется Python 3.12+. Выполняйте команды из корня репозитория в [виртуальном окружении](../README.md#установка-и-проверка). Если оно не активировано, замените `python` на `.\.venv\Scripts\python.exe` в Windows или `./.venv/bin/python` в Linux и macOS.

```sh
python -m pip install -e ".[dev,backend]"
python -m pip check
python -m pytest -q
```

Без флага `--postgres` тесты с PostgreSQL пропускаются.

## Локальная база для API и интеграционных тестов

[Docker Compose](../compose.yaml) запускает PostgreSQL 17 локально. При первом запуске с пустым томом контейнер создаёт пользователя и базу. Дамп БД не требуется.

Если в корне проекта ещё нет `.env`, скопируйте [`.env.example`](../.env.example) в `.env` и задайте `POSTGRES_PASSWORD`. Для API заполните все четыре поля `*_TOKEN` разными случайными строками из латинских букв и цифр. Храните пароли и токены локально.

Запустите Docker. По умолчанию для подключения используется `127.0.0.1:55432`. Если порт занят, измените `POSTGRES_PORT` в `.env`.

```sh
docker compose up -d db
docker compose exec db pg_isready -h 127.0.0.1 -U school_user -d school_lab
```

Если сервер ещё запускается, повторяйте вторую команду до сообщения `accepting connections`. Она выполняется внутри контейнера. Если меняли `POSTGRES_USER` или `POSTGRES_DB`, подставьте свои значения.

Создайте таблицы с помощью [миграций Alembic](../migrations/versions/) и запустите полный набор тестов.

```sh
python -m alembic upgrade head
python -m alembic current
python -m pytest -q --postgres
```

На теге `lab-3` ожидается ревизия `0002 (head)`. После изменений ЛР 4 актуальна `0004 (head)`. Интеграционные тесты создают и удаляют временные схемы в той же базе. Данные приложения сохраняются в томе Docker. Для уже созданной базы используйте исходный пароль.

## Запуск API

```sh
python -m uvicorn school_backend.api:create_app --factory --host 127.0.0.1 --port 8000 --workers 1
```

Запускайте один процесс Uvicorn без автоперезагрузки. Если используется [контейнерный API ЛР 4](../lab_4_info/README.md), второй экземпляр API запускать нельзя. Откройте [Swagger UI](http://127.0.0.1:8000/docs) и в **Authorize** вставьте значение токена из `.env` без префикса `Bearer`.

| Токен | Пользователь | Доступ |
|---|---|---|
| `STUDENT_1_TOKEN` | `student-001` | Свои сдачи |
| `STUDENT_2_TOKEN` | `student-002` | Свои сдачи |
| `TEACHER_1_TOKEN` | `teacher-001` | Работы по `assignment-01` и `squares` |
| `TEACHER_2_TOKEN` | `teacher-002` | Работы по `vowels` |

### От сдачи до отчёта

Используйте `STUDENT_1_TOKEN`. Для отправки запроса выберите **Try it out**, заполните поля и нажмите **Execute**.

<details>
<summary>Тело запроса для POST /submissions</summary>

```json
{
  "schema_version": 1,
  "submission_id": "example-001",
  "student_id": "student-001",
  "assignment_id": "squares",
  "submitted_at": "2026-09-10T12:00:00+03:00",
  "text": "Синтетический пример для проверки API.",
  "code": "def solve(values):\n    return sum(x * x for x in values if x >= 0)\n",
  "template_id": null,
  "ai_declaration": {
    "used": true,
    "tool": "ИИ",
    "purpose": "Учебный пример",
    "verified_by_student": false
  }
}
```

</details>

1. Отправьте пример в `POST /submissions`. Первая отправка вернёт `201`, повтор той же сдачи — `200`.
2. В `POST /submissions/{submission_id}/analysis` задайте `submission_id` = `example-001`, `Idempotency-Key` = `example-run-1` и тело `{"analyzer_id":"similarity"}`. Из ответа `202` скопируйте `job_id`. Для нового запуска укажите новый ключ.
3. Проверьте `GET /jobs/{job_id}`. После `succeeded` запросите `GET /submissions/{submission_id}/reports` для `example-001`. До завершения анализ можно отменить через `POST /jobs/{job_id}/cancel`.

Для остановки API нажмите Ctrl+C.

## Измерения

Команда `python -m school_backend.benchmark` повторяет замеры без сервера и БД и перезаписывает [результаты](results/benchmark.json).
