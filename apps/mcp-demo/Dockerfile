# Build context: repository root.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

COPY apps/mcp-demo /src/apps/mcp-demo
RUN pip install /src/apps/mcp-demo \
    && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin iakare

USER 10001
EXPOSE 8090
HEALTHCHECK --interval=10s --timeout=3s --retries=5 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8090/health', timeout=3)"]
CMD ["python", "-m", "iakare_mcp_demo", "--host", "0.0.0.0", "--port", "8090"]
