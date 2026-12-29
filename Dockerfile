FROM ghcr.io/astral-sh/uv:0.11.3 AS uv

FROM python:3.12-slim-bookworm AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH"

COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app

COPY pyproject.toml uv.lock ./

FROM base AS test
RUN uv sync --locked
COPY crawler_ai ./crawler_ai
COPY alembic ./alembic
COPY tests ./tests
COPY demo ./demo
COPY dashboard ./dashboard
CMD ["sh", "-ec", "ruff check . && ruff format --check . && isort --check-only . && pytest -q"]

FROM base AS dashboard
COPY dashboard/requirements.txt ./dashboard/requirements.txt
RUN uv venv /opt/venv && uv pip install -r dashboard/requirements.txt
COPY crawler_ai/__init__.py crawler_ai/url_keys.py ./crawler_ai/
COPY crawler_ai/services/textclean.py ./crawler_ai/services/textclean.py
COPY .streamlit ./.streamlit
COPY dashboard ./dashboard
COPY demo ./demo
EXPOSE 8501
CMD ["streamlit", "run", "dashboard/app.py", "--server.address=0.0.0.0", "--server.port=8501", "--browser.serverAddress=localhost"]

FROM base AS runtime
RUN uv sync --locked --no-dev && playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*
COPY crawler_ai ./crawler_ai
COPY alembic ./alembic
COPY alembic.ini sources.yml ./
EXPOSE 8000
CMD ["sh", "-ec", "alembic upgrade head && exec uvicorn crawler_ai.main:app --host 0.0.0.0 --port 8000"]
