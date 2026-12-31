FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim AS builder

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

COPY pyproject.toml README.md main.py ./
COPY cargr ./cargr

RUN uv venv /app/.venv && \
    uv pip install --python /app/.venv/bin/python .

FROM python:3.13-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    CARGR_BROWSER_CHANNEL="" \
    CARGR_HEADLESS=false \
    CARGR_OFFSCREEN=true \
    CARGR_WARM_ON_STARTUP=false \
    CARGR_SESSION_PATH=/tmp/cargr/session.json

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    xvfb \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /app/.venv /app/.venv

RUN /app/.venv/bin/playwright install --with-deps chromium

COPY main.py ./
COPY cargr ./cargr

RUN groupadd -r appuser && useradd -r -g appuser appuser && \
    chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

CMD ["xvfb-run", "-a", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
