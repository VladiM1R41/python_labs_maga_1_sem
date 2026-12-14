FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml README.md constraints.txt ./
COPY src/ src/
RUN python -m pip install --no-cache-dir -c constraints.txt ".[backend]" \
    && python -m pip check \
    && useradd --create-home --uid 10001 school
COPY alembic.ini ./
COPY migrations/ migrations/
COPY data/ data/
USER school
EXPOSE 8000
CMD ["sh", "-c", "python -m alembic upgrade head && exec python -m uvicorn school_backend.api:create_app --factory --host 0.0.0.0 --port 8000 --workers 1 --no-access-log"]
