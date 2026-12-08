ARG BUILD_FROM=python:3.12-slim
FROM ${BUILD_FROM}

ARG APP_VERSION=1.0.0

LABEL org.opencontainers.image.title="DenkiBridge" \
      org.opencontainers.image.description="Wi-SUN Route-B (ECHONET Lite 0x0288) to Home Assistant MQTT & Web UI bridge" \
      org.opencontainers.image.version="${APP_VERSION}" \
      org.opencontainers.image.licenses="MIT"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    APP_VERSION="${APP_VERSION}"

WORKDIR /app

COPY pyproject.toml ./
COPY app ./app

RUN pip install --no-cache-dir .

EXPOSE 8099

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8099/api/health', timeout=3)"

CMD ["python3", "-m", "app.main"]
