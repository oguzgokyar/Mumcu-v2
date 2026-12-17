# ==============================================================================
# Mumcu v2 (SMC Studio) - Multi-Stage Production Dockerfile (Ubuntu / Coolify)
# ==============================================================================

# --- Stage 1: React + TypeScript + Vite Frontend Derlemesi ---
FROM node:22-alpine AS frontend-builder

WORKDIR /build/frontend

# Önce yalnızca paket manifestlerini kopyala (Docker layer cache)
COPY app/frontend/package.json app/frontend/package-lock.json ./
RUN npm ci

# Frontend kaynaklarını kopyala ve derle
COPY app/frontend/ ./
RUN npm run build


# --- Stage 2: Python 3.13 Backend + Statik Frontend Runtime ---
FROM python:3.13-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    SMC_CREDIT=0 \
    TZ=UTC \
    PORT=8000 \
    SMC_RUNTIME_ENV=docker \
    SMC_SQLITE_PATH=/app/data/smc_studio.db \
    SMC_HISTORICAL_DIR=/app/data/historical \
    SMC_CALENDAR_PARQUET=/app/data/historical/economic_calendar_4y.parquet \
    SMC_HOLIDAYS_CACHE=/app/data/historical/market_holidays_cache.json \
    SMC_CUSTOM_STRATEGIES_DIR=/app/data/custom_strategies \
    SMC_NOTES_DIR=/app/data/notlar

# Coolify / CI build argümanları (çalışan sürüm kimliği için)
ARG SOURCE_COMMIT=""
ARG APP_COMMIT=""
ARG APP_BRANCH="master"
ARG APP_VERSION="2.0.0"
ARG APP_BUILD_TIME=""

ENV SOURCE_COMMIT="${SOURCE_COMMIT}" \
    APP_COMMIT="${APP_COMMIT}" \
    APP_BRANCH="${APP_BRANCH}" \
    APP_VERSION="${APP_VERSION}" \
    APP_BUILD_TIME="${APP_BUILD_TIME}"

WORKDIR /app

# Sistem bağımlılıkları: tzdata (America/New_York DST için) ve curl (healthcheck için)
RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata curl \
    && rm -rf /var/lib/apt/lists/*

# Önce Python bağımlılıklarını kur (pandas/numba/pyarrow cache'te kalsın)
COPY app/backend/requirements.txt ./app/backend/requirements.txt
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r app/backend/requirements.txt

# 4 yıllık statik tarihsel arşivi koddan ÖNCE tohum dizinine kopyala (layer cache)
COPY data/historical ./seed_data/historical

# Konfigürasyon, başlangıç notları ve backend kaynak kodu
COPY config ./config
COPY notlar ./seed_data/notlar
COPY app/__init__.py ./app/__init__.py
COPY app/backend ./app/backend

# Stage 1'den derlenmiş React SPA çıktısını kopyala
COPY --from=frontend-builder /build/frontend/dist ./app/frontend/dist

# Entrypoint betiği (Windows CRLF korumalı)
COPY docker-entrypoint.sh /app/docker-entrypoint.sh
RUN sed -i 's/\r$//' /app/docker-entrypoint.sh \
    && chmod +x /app/docker-entrypoint.sh

# Kalıcı veri klasörünü hazırla (Coolify Persistent Storage buraya bağlanır)
RUN mkdir -p /app/data/historical /app/data/uploads /app/data/custom_strategies /app/data/backups /app/data/notlar

VOLUME ["/app/data"]

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=25s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:${PORT:-8000}/api/v1/health" || exit 1

ENTRYPOINT ["/app/docker-entrypoint.sh"]
