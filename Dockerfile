# syntax=docker/dockerfile:1
# Minimal container for Monitor Woo API (development & deployment)
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# Optional: build arg for extra pip index (example)
# ARG PIP_EXTRA_INDEX_URL
# ENV PIP_EXTRA_INDEX_URL=${PIP_EXTRA_INDEX_URL}

# Create non-root user
RUN adduser --disabled-password --gecos "" app
WORKDIR /app

# Copy project metadata first (leverage layer caching for dependency installs)
COPY pyproject.toml README.md ./

# Copy source & resources (keep source layout so config/example.json is discoverable)
COPY src ./src
COPY config ./config
COPY schemas ./schemas
COPY woocommerce-order-created.json ./

# Install dependencies + package in editable mode so config directory is found by runtime path logic
RUN pip install --upgrade pip && \
    pip install -e '.[api,client]' && \
    apt-get update && \
    apt-get install -y curl && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

USER app
EXPOSE 8000

# Simple curl-based healthcheck for readability
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 CMD curl -f http://127.0.0.1:8000/health || exit 1

# Runtime environment variables (set at container run time):
#   MONITOR_USER   (required if config.extensions.monitorClient.autoPost=true)
#   MONITOR_PASS   (required if config.extensions.monitorClient.autoPost=true)
#   HOST           (optional, default 0.0.0.0 — listening interface)
#   PORT           (optional, default 8000   — listening port)
#   LOG_LEVEL      (optional, overrides config.logging.level; e.g. debug, info)
# These do NOT bake secrets into the image; supply with -e / compose env.

# Default command: start API (PORT configurable)
ENV PORT=8000 HOST=0.0.0.0
CMD ["monitor-woo-api"]
