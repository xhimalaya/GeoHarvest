FROM node:20-slim AS frontend-builder

WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build
FROM python:3.11-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app:/app/src \
    GEOHARVEST_HOST=0.0.0.0 \
    GEOHARVEST_PORT=9009 \
    DEBIAN_FRONTEND=noninteractive \
    UV_HTTP_TIMEOUT=300 \
    UV_CONCURRENT_DOWNLOADS=4
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    gdal-bin \
    libgdal-dev \
    libgeos-dev \
    libproj-dev \
    gcc \
    g++ \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv

WORKDIR /app
COPY requirements.txt ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv pip install --system \
    --index-url https://mirrors.aliyun.com/pypi/simple/ \
    --extra-index-url https://pypi.org/simple/ \
    -r requirements.txt

COPY backend/ ./backend/
COPY src/ ./src/
COPY configs/ ./configs/
COPY research/ ./research/
COPY resources/ ./resources/
COPY geoharvest.py pyproject.toml ./
COPY entrypoint.sh /app/entrypoint.sh
RUN chmod +x /app/entrypoint.sh && \
    mkdir -p artifacts/ops data/catalog/collections data/catalog/toposheets data/aois data/downloads data/processed data/credentials data/custom
COPY --from=frontend-builder /app/frontend/dist ./frontend/dist

RUN useradd -m -u 1000 -s /bin/bash geouser && \
    chown -R geouser:geouser /app
EXPOSE 9009

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -f http://localhost:9009/api/health || exit 1

ENTRYPOINT ["/app/entrypoint.sh"]
CMD ["python3", "geoharvest.py", "--host", "0.0.0.0", "--port", "9009", "--no-browser"]
