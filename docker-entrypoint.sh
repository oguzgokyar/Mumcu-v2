#!/bin/sh
set -eu

DATA_DIR="/app/data"
SEED_HISTORICAL="/app/seed_data/historical"
TARGET_HISTORICAL="${SMC_HISTORICAL_DIR:-/app/data/historical}"
CUSTOM_STRAT_DIR="${SMC_CUSTOM_STRATEGIES_DIR:-/app/data/custom_strategies}"
SEED_NOTES="/app/seed_data/notlar"
TARGET_NOTES="${SMC_NOTES_DIR:-/app/data/notlar}"

mkdir -p "$DATA_DIR" "$TARGET_HISTORICAL" "$DATA_DIR/uploads" "$CUSTOM_STRAT_DIR" "$DATA_DIR/backups" "$TARGET_NOTES"

# Kalıcı volume içindeki tarihsel arşiv eksikse başlangıç tohumundan kopyala (mevcut dosyaları ezme)
if [ -d "$SEED_HISTORICAL" ]; then
    echo "[entrypoint] Tarihsel arşiv kontrol ediliyor ($TARGET_HISTORICAL)..."
    cp -rn "$SEED_HISTORICAL"/. "$TARGET_HISTORICAL"/ 2>/dev/null || true
fi

# Kalıcı volume içindeki notlar eksikse başlangıç tohumundan kopyala (mevcut dosyaları ezme)
if [ -d "$SEED_NOTES" ]; then
    cp -rn "$SEED_NOTES"/. "$TARGET_NOTES"/ 2>/dev/null || true
fi

# Eğer derleme zamanı verilmemişse açılış zamanını yedek olarak bırakma (uygulama zaten yönetir)
echo "[entrypoint] SMC Studio başlatılıyor -> 0.0.0.0:${PORT:-8000} (tek worker)"
exec uvicorn app.backend.main:app \
    --host 0.0.0.0 \
    --port "${PORT:-8000}" \
    --workers 1 \
    --proxy-headers \
    --forwarded-allow-ips="*"
