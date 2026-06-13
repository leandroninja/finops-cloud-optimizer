# ── Build stage ───────────────────────────────────────────────────────────────
FROM python:3.11-slim AS builder

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc libpq-dev curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir --target=/install -r requirements.txt

# ── Production stage ──────────────────────────────────────────────────────────
FROM python:3.11-slim AS production

LABEL org.opencontainers.image.title="FinOps Cloud Optimizer API" \
      org.opencontainers.image.description="Multi-cloud cost optimization REST API" \
      org.opencontainers.image.source="https://github.com/leandroninja/finops-cloud-optimizer" \
      org.opencontainers.image.licenses="MIT"

RUN apt-get update && apt-get install -y --no-install-recommends libpq5 curl \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -r finops && useradd -r -g finops -u 10001 finops

WORKDIR /app

COPY --from=builder /install /usr/local/lib/python3.11/site-packages
COPY --chown=finops:finops src/ ./src/
COPY --chown=finops:finops config/ ./config/

RUN chmod -R 550 /app

USER finops

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=8000

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=15s --retries=3 \
  CMD curl -f http://localhost:8000/health || exit 1

ENTRYPOINT ["python", "-m", "uvicorn", "src.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
