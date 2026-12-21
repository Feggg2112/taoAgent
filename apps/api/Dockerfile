FROM python:3.11-slim

WORKDIR /app

COPY pyproject.toml alembic.ini ./
COPY app ./app
COPY alembic ./alembic

RUN pip install --no-cache-dir .

ENV AGENT_STUDIO_CONFIG_DIR=/app/config
ENV AGENT_STUDIO_STORAGE_DIR=/app/storage
ENV ALLOWED_HOSTS=localhost,127.0.0.1,api

EXPOSE 8765

HEALTHCHECK --interval=10s --timeout=3s --start-period=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/api/health')"

CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8765 --no-access-log"]
