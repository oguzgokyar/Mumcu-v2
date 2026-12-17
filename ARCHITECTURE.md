# Mumcu-v2 (SMC Studio) — Mimari & AI Navigasyon Haritası

Bu dosya hem geliştiricilerin hem de AI kodlama araçlarının projede tek adımda doğru modüle ulaşması için hazırlanmıştır.

## Mimari İlkeler (Yalın & AI-Dostu)
- **Düz modül yapısı:** Gereksiz soyutlama (Factory/Repository/Facade) yok; doğrudan import edilir.
- **Dosya boyutu hedefi:** Yeni ve güncellenen dosyalar **~250–600 satır** aralığında tutulur; 1.000 satırı aşan bölümler düz alt modüllere/bileşenlere ayrılır.
- **Sıfır look-ahead kuralı:** Tüm stratejiler ve backtest simülatörü yalnızca kapanmış mumları kullanır.
- **Performans hattı:** FastAPI `GZipMiddleware`, provider başına paylaşımlı `httpx.AsyncClient` havuzu, `MarketDataRouter` in-flight singleflight coalescing, `MultiAssetScanner` paralel TF tarama + kapalı mum SMC önbelleği, frontend `React.lazy` sayfa bölme.

---

## Backend Haritası (`app/backend/`)

| Alan | Dosyalar | Sorumluluk |
|---|---|---|
| Giriş & DI | [main.py](app/backend/main.py), [state.py](app/backend/api/state.py), [websocket_hub.py](app/backend/api/websocket_hub.py) | FastAPI app, GZip, Basic Auth, WebSocket tick coalescer, arka plan döngüsü |
| REST API | [routes.py](app/backend/api/routes.py) + `api/routers/` (`market.py`, `strategies.py`, `notes.py`, `autopilot.py`, `signals.py`, `backtest.py`, `bridge.py`, `_shared.py`) | `/api/v1/*` uç noktaları (alan bazlı düz router'lar, Strateji Notları ve Cihaz Köprüsü dahil) |
| Tarama & Otopilot | [scanner.py](app/backend/engine/scanner.py), [autopilot.py](app/backend/engine/autopilot.py), [device_gateway.py](app/backend/engine/device_gateway.py), [shields.py](app/backend/engine/shields.py), [decision_chain.py](app/backend/engine/decision_chain.py) | Paralel çoklu-TF tarayıcı, Paper Otopilot, Cihaz Köprüsü (MT5) istemcisi, kalkanlar |
| Backtest Paketi | `engine/backtest/` (`__init__.py`, `signals.py`, `simulator.py`, `metrics.py`, `engine.py`) | O(N) causal sinyal üretimi, kronolojik simülasyon, metrikler, çoklu sembol orkestrasyonu |
| SMC & Grafikler | [smc_causal.py](app/backend/engine/smc_causal.py), [chart_overlays.py](app/backend/engine/chart_overlays.py), [ai_dossier.py](app/backend/engine/ai_dossier.py) | Nedensel FVG/OB/BOS/Swing/Likidite, tek kaynaklı grafik overlay hattı ve tek kaynaklı AI Analiz Paketi (Backtest + Sinyaller) |
| Veri Sağlayıcılar | [router.py](app/backend/providers/router.py), [biquote_ws.py](app/backend/providers/biquote_ws.py), [biquote_rest.py](app/backend/providers/biquote_rest.py), [yahoo_provider.py](app/backend/providers/yahoo_provider.py), [historical_archive.py](app/backend/providers/historical_archive.py) | Hibrit canlı akış, singleflight cache, 4 yıllık Parquet arşivi |
| Stratejiler | [base.py](app/backend/strategies/base.py), [registry.py](app/backend/strategies/registry.py) + 7 yerleşik strateji dosyası | `BaseStrategy` sözleşmesi, AST + dry-run özel strateji yükleyici |
| Depolama (SQLite WAL) | [db.py](app/backend/storage/db.py), [db_trading.py](app/backend/storage/db_trading.py), [db_backtest.py](app/backend/storage/db_backtest.py) | Şema/migrasyon/ayarlar + trading ve backtest mixin'leri |
| Strateji Notları | [notes_store.py](app/backend/engine/notes_store.py), `notlar/` | Kök dizindeki `notlar/` klasöründe özel kategori alt klasörlü, etiketli YAML frontmatter `.md` deposu |

---

## Frontend Haritası (`app/frontend/src/`)

- **Giriş & Yönlendirme:** [App.tsx](app/frontend/src/App.tsx) (`React.lazy` sayfa yükleme), [router.ts](app/frontend/src/utils/router.ts), [api.ts](app/frontend/src/services/api.ts), [types/index.ts](app/frontend/src/types/index.ts)
- **Sayfalar (`pages/`):**
  - `LiveCockpit.tsx` — Canlı grafik ve SMC katmanları
  - `MultiScanner.tsx` — Çoklu varlık × çoklu strateji matrisi
  - `AutopilotDesk.tsx` — Paper Otopilot ve işlem geçmişi
  - `SettingsPage.tsx` — Veri sağlığı, yedekleme ve GitHub/Coolify güncelleme
  - `SignalsPage.tsx` + `pages/signals/SignalsFeedSidebar.tsx` — Sinyal akışı ve kokpit
  - `StrategiesPage.tsx` + `pages/strategies/` (`GlobalSettingsTab.tsx`, `CustomStrategyModal.tsx`, `StrategyNotesTab.tsx`, `NotesSidebar.tsx`, `MarkdownPreview.tsx`) — Strateji merkezi ve Markdown not defteri
  - `BacktestStudio.tsx` + `pages/backtest/` (`backtestHelpers.ts`, `BacktestSummaryTables.tsx`, `BacktestTradesTable.tsx`) — 4 yıllık backtest stüdyosu
- **Ortak Grafik & AI Bileşenleri (`components/`):** `ChartCanvas.tsx`, `SmcChartPrimitives.ts`, `SmcLabelPlacer.ts`, `StrategyChartPanel.tsx`, `AiDossierModal.tsx`, `AiDossierActions.tsx`, `EquityChart.tsx`, `DynamicParamsForm.tsx`, `CockpitCards.tsx`

---

## Hızlı Komutlar

```powershell
# Backend testleri (68 test)
$env:PYTHONPATH='.'; .\.venv\Scripts\python.exe -m pytest tests/app -q

# Frontend tip kontrolü & üretim derlemesi
Set-Location app/frontend; npm run build; Set-Location ../..

# Uygulamayı başlat (http://127.0.0.1:8000)
.\start_smc_studio.ps1
```
