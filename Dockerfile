# ==========================================
# Stage 1: Build Frontend Assets
# ==========================================
FROM node:20-slim AS frontend-builder

WORKDIR /app/frontend

# Copy package manifests and install frontend dependencies
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

# Copy frontend source files and compile SPA with Vite
COPY frontend/ ./
RUN npm run build

# ==========================================
# Stage 2: Final Geospatial Runner
# ==========================================
FROM python:3.11-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app:/app/src \
    GEOHARVEST_HOST=0.0.0.0 \
    GEOHARVEST_PORT=9009 \
    DEBIAN_FRONTEND=noninteractive \
    UV_HTTP_TIMEOUT=300 \
    UV_CONCURRENT_DOWNLOADS=4

# Install essential system dependencies for GDAL/PROJ/GEOS and networking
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

# Install uv for fast, reliable package resolution and parallel downloads
COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv

WORKDIR /app

# Install Python backend dependencies
COPY requirements.txt ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv pip install --system \
    --index-url https://mirrors.aliyun.com/pypi/simple/ \
    --extra-index-url https://pypi.org/simple/ \
    -r requirements.txt

# Copy backend code, GeoHarvest AI modules, research modules, configurations, and launcher
COPY backend/ ./backend/
COPY src/ ./src/
COPY configs/ ./configs/
COPY research/ ./research/
COPY resources/ ./resources/
COPY geoharvest.py pyproject.toml ./

# Create base data directories without failing if host data subfolders are absent
COPY entrypoint.sh /app/entrypoint.sh
RUN chmod +x /app/entrypoint.sh && \
    mkdir -p artifacts/ops data/catalog/collections data/catalog/toposheets data/aois data/downloads data/processed data/credentials data/custom

# Copy compiled frontend from frontend-builder stage
COPY --from=frontend-builder /app/frontend/dist ./frontend/dist

# Create non-root user (UID 1000) and grant ownership of /app
RUN useradd -m -u 1000 -s /bin/bash geouser && \
    chown -R geouser:geouser /app

# Expose default application port
EXPOSE 9009

# Container healthcheck
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -f http://localhost:9009/api/health || exit 1

# Initialize required runtime directories and launch GeoHarvest server
ENTRYPOINT ["/app/entrypoint.sh"]
CMD ["python3", "geoharvest.py", "--host", "0.0.0.0", "--port", "9009", "--no-browser"]
