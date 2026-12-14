# Mumcu v2 (SMC Studio)

Çoklu strateji destekli, modüler **Canlı Takip**, **Çoklu Varlık Tarayıcısı**, **Strateji Merkezi**, **Paper Otopilot** ve **4 Yıllık Sıfır Look-Ahead Çoklu Zaman Dilimli Backtest** platformu.

## Temel Özellikler

- **Canlı Takip Kokpiti (`LiveCockpit`):** Biquote WebSocket/REST ve Yahoo Finance hibrit veri akışı, TradingView Lightweight Charts üzerinde FVG, Order Block, BOS/CHoCH, Likidite, 200MA/5MA ve canlı POI / R:R kurulum kutuları; strateji seçimine göre otomatik zaman dilimi eşleşmesi.
- **Çoklu Varlık × Çoklu Strateji Tarayıcı (`MultiScanner`):** Pariteler, emtialar, endeksler ve hisseler için eşzamanlı canlı matris taraması (`OTO (Strateji)` çoklu-TF veya sabit periyot).
- **Strateji Merkezi (`StrategiesPage`):** Tek kaynaklı (Single Source of Truth) varsayılan parametre ve zaman dilimi yönetimi, yerleşik/özel strateji yönetimi, AST + 230 mum dry-run doğrulamalı özel Python strateji ekleme/silme, global otopilot tarama ve güvenlik kalkanı yapılandırması.
- **Paper Otopilot (`AutopilotDesk`):** Gerçek zamanlı kâğıt işlem motoru, risk bazlı lot hesabı, günlük devre kesici (circuit breaker), takvim/rollover, TradingView yüksek etkili haber kalkanı, cooldown, fiyat kayması ve aynı bölge TTL korumaları.
- **4 Yıllık Çoklu-TF Backtest Stüdyosu (`BacktestStudio`):** HistData M1 + Biquote birleşik Parquet arşivi, sıfır look-ahead kronolojik simülasyon, `Strateji Varsayılanı (Otomatik)` ve `Sabit Periyot` modları, NY Close (TV) / UTC hizalama, 200MA ısınma tamponu, dinamik seans spread'i, komisyon ve haber kalkanı.

## Kurulum ve Çalıştırma

### 1. Python Ortamı (Backend)

```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install -r app/backend/requirements.txt
```

### 2. Arayüz Derlemesi (Frontend)

```powershell
cd app/frontend
npm install
npm run build
cd ../..
```

### 3. Sunucuyu Başlatma

```powershell
.\start_smc_studio.ps1
```

veya doğrudan:

```powershell
$env:PYTHONPATH='.'
.\.venv\Scripts\python.exe -m uvicorn app.backend.main:app --host 127.0.0.1 --port 8000
```

Arayüz `http://127.0.0.1:8000` adresinde açılır.

## Proje Yapısı

```text
├── app/
│   ├── backend/          # FastAPI, WebSocket, veri sağlayıcılar, stratejiler, otopilot & backtest motorları
│   └── frontend/         # React 19 + TypeScript + Vite + Tailwind v4 + Lightweight Charts
├── config/
│   └── instruments.yaml  # İzleme listesi ve enstrüman tanımları
├── data/                 # SQLite veritabanı ve 4 yıllık Parquet tarihsel veri/haber arşivleri
├── tests/
│   ├── app/              # Backend birim ve entegrasyon testleri
│   └── fixtures/         # Örnek yerel CSV test verisi
└── start_smc_studio.ps1  # Tek komutla başlatma betiği
```

## Testler

```powershell
$env:PYTHONPATH='.'
.\.venv\Scripts\python.exe -m pytest tests/app -q
```

## Ubuntu VPS & Coolify Dağıtımı

Docker / Coolify kurulumu, kalıcı depolama (`/app/data`), Basic Auth güvenliği ve Ayarlar sayfasından GitHub sürüm kontrollü tek tık güncelleme adımları için [DEPLOY_COOLIFY.md](DEPLOY_COOLIFY.md) rehberine bakın.
