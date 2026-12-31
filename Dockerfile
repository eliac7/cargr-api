FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim AS builder

ENV UV_LINK_MODE=copy

WORKDIR /app

COPY pyproject.toml uv.lock README.md ./

RUN uv sync --locked --no-dev --no-install-project

COPY main.py ./
COPY cargr ./cargr

RUN uv sync --locked --no-dev --no-editable

FROM python:3.13-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    HOME=/home/appuser \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    CARGR_BROWSER_CHANNEL="" \
    CARGR_HEADLESS=false \
    CARGR_OFFSCREEN=true \
    CARGR_BROWSER_NO_SANDBOX=true \
    CARGR_BROWSER_DISABLE_DEV_SHM=true \
    CARGR_BROWSER_DISABLE_CRASHPAD=true \
    CARGR_WARM_ON_STARTUP=false \
    CARGR_SESSION_PATH=/data/session.json

WORKDIR /app

COPY --from=builder /app/.venv /app/.venv

RUN apt-get update && \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    xvfb \
    xauth \
    ca-certificates \
    libatomic1 && \
    DEBIAN_FRONTEND=noninteractive /app/.venv/bin/playwright install --with-deps chromium && \
    rm -rf /var/lib/apt/lists/*

COPY main.py ./
COPY cargr ./cargr

RUN groupadd -r appuser && useradd -r -g appuser appuser && \
    install -d -o appuser -g appuser /data /home/appuser && \
    chown -R appuser:appuser /app && \
    chmod -R a+rX /ms-playwright

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3).status == 200 else 1)"]

CMD ["xvfb-run", "-a", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
