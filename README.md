# ЛР 1. Приём работ и расширяемые анализаторы

Основной трек Backend. Входные модели проверяются через Pydantic 2, а сервис приёма работает со сдачами в памяти. HTTP-интерфейс и постоянное хранилище появятся в последующих работах.

## Установка и тесты

Нужен Python 3.12 или новее. Из корня проекта в PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install ".[dev]"
.\.venv\Scripts\python.exe -m pytest
```
