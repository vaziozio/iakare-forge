# Build context: repository root.
FROM python:3.13-slim
ARG IAKARE_VERSION=dev
LABEL org.opencontainers.image.title="iakare-forge-api" \
      org.opencontainers.image.version="${IAKARE_VERSION}" \
      org.opencontainers.image.licenses="Apache-2.0"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

COPY packages/core /src/packages/core
COPY packages/runtime /src/packages/runtime
COPY apps/api /src/apps/api
RUN pip install /src/packages/core /src/packages/runtime /src/apps/api \
    && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin iakare

USER 10001
WORKDIR /src/apps/api
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --retries=5 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=3)"]
# Migrations are explicit and reversible (alembic downgrade -1). setup migrates as the owner and creates or updates
# the application role the API then connects as (ADR-0032). The production package (infra/production) runs setup as a
# job of its own and starts the API without it, so the API never holds the owner's credentials (ADR-0053).
CMD ["sh", "-c", "python -m iakare_api.dbadmin setup && exec uvicorn iakare_api.main:app_factory --factory --host 0.0.0.0 --port 8000 --no-server-header"]
