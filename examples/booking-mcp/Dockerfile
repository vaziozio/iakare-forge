# Build context: repository root.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

COPY examples/booking-mcp /src/examples/booking-mcp
RUN pip install /src/examples/booking-mcp \
    && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin iakare \
    && mkdir /data && chown 10001 /data

USER 10001
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --retries=5 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=3)"]
CMD ["python", "-m", "iakare_booking_demo", "--host", "0.0.0.0", "--port", "8080"]
