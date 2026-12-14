# ЛР 4. Надёжность интеллектуального сервиса и релиз

**Backend · основной уровень** · [Отчёт](REPORT.md) · [Использование ИИ](AI_USAGE.md)

Сервис принимает учебную работу, проверяет сходство с примерами из корпуса и сохраняет отчёт. Преподаватель изучает совпадения и оставляет решение для студента. Код из сдач не запускается.

## Запуск в Docker

Нужны Docker с Compose v2 и доступ к сети при первой сборке. Все команды выполняйте из корня репозитория.

1. Если файла `.env` ещё нет, создайте его из [`.env.example`](../.env.example). В Windows CMD выполните `copy .env.example .env`, в Linux и macOS — `cp .env.example .env`.
2. В `.env` заполните `POSTGRES_PASSWORD` и четыре поля `*_TOKEN`. Для каждого токена используйте отдельную случайную строку из латинских букв и цифр. Не публикуйте `.env`.
3. Если порты заняты, измените `POSTGRES_PORT` (по умолчанию 55432) или добавьте `API_PORT` (по умолчанию 8000). В адресах ниже используйте свой порт API.

**При обновлении с ЛР 3** сначала остановите локальный Uvicorn и сделайте резервную копию БД. Сохраните прежние реквизиты подключения, имя проекта Compose и том `postgres_data`. На одну БД допускается только один экземпляр API с одним процессом Uvicorn.

```sh
docker compose config --quiet
docker compose up -d --build --wait
docker compose ps
docker compose exec api python -m alembic current
```

Ожидаются два сервиса со статусом `healthy` и ревизия `0004 (head)`. API применяет миграции автоматически. [Проверка процесса](http://127.0.0.1:8000/health/live) показывает, что сервер отвечает. [Проверка готовности](http://127.0.0.1:8000/health/ready) возвращает `200`, когда исполнитель готов и БД доступна, иначе — `503`.

Для остановки выполните `docker compose stop`, для повторного запуска — `docker compose up -d --wait`. Если после восстановления БД исполнитель по-прежнему недоступен, проверьте `docker compose logs api` и перезапустите его командой `docker compose restart api`.

## От сдачи до обратной связи

Откройте [Swagger UI](http://127.0.0.1:8000/docs). В **Authorize** вставьте значение `STUDENT_1_TOKEN` из `.env` без префикса `Bearer`. Для смены роли используйте **Logout**, затем **Authorize**. Запросы выполняйте через **Try it out** и **Execute**.

**1. Студент.** Отправьте синтетический пример в `POST /submissions`. Первая отправка вернёт `201`, повтор той же сдачи — `200`.

```json
{
  "schema_version": 1,
  "submission_id": "review-demo-1",
  "student_id": "student-001",
  "assignment_id": "squares",
  "submitted_at": "2026-09-10T12:00:00+03:00",
  "text": "Учебная работа для проверки сервиса.",
  "code": "from typing import Iterable\n\ndef solve(values: Iterable[int]) -> int:\n    return sum(x * x for x in values if x >= 0)\n",
  "template_id": "squares-v1",
  "ai_declaration": {
    "used": true,
    "tool": "ИИ",
    "purpose": "Подготовка учебного примера",
    "verified_by_student": true
  }
}
```

В `POST /submissions/{submission_id}/analysis` укажите `submission_id` = `review-demo-1`, заголовок `Idempotency-Key` = `review-run-1` и тело `{"analyzer_id":"similarity"}`. Из ответа `202` скопируйте `job_id`. Проверяйте статус через `GET /jobs/{job_id}`. При `succeeded` переходите к следующему шагу, при ошибке проверьте `error_code`.

**2. Преподаватель.** Войдите с `TEACHER_1_TOKEN`. В `GET /submissions/{submission_id}/reports` укажите `review-demo-1`, изучите пояснения и строки `evidence`, скопируйте `report_id`.

Выполните `POST /reports/{report_id}/decisions` с телом `{"outcome":"needs_clarification","rationale":"Поясните вычисление суммы."}`. После ответа `201` проверьте запись через `GET /reports/{report_id}/decisions`. Затем отправьте второе решение `{"outcome":"no_issue","rationale":"Пояснение принято."}` и убедитесь, что в истории сохранились оба решения.

**3. Студент.** Вернитесь к `STUDENT_1_TOKEN`. Получите свой отчёт через `GET /submissions/{submission_id}/reports` и последнее решение через `GET /reports/{report_id}/feedback`. Студент видит дату и обоснование. Запрос полной истории решений вернёт `403`.

## Автоматические проверки

Для локальных тестов создайте и активируйте [виртуальное окружение Python 3.12+](../README.md#установка-и-проверка). Установите зависимости командой `python -m pip install -e ".[dev,backend]"`. [Команды запуска тестов и эксперимента](REPORT.md#команды-проверки) приведены в отчёте.

Для тестов с `--postgres` достаточно запустить `docker compose up -d --wait db`. Тесты подключаются по настройкам из `.env`, создают и удаляют временные схемы. Пользователю БД нужны права на создание схем.

При независимой проверке в чистом окружении сохраните версию проекта, команды, статусы контейнеров, ревизию БД и результаты проверки готовности и сквозного сценария.
