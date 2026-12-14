# Ubuntu VPS + Coolify Kurulum & Güncelleme Rehberi

Bu rehber, **Mumcu v2 (SMC Studio)** uygulamasının private GitHub reposundan (`master` dalı) Coolify ile yönetilen Ubuntu VPS üzerinde kalıcı veri, güvenlik ve arayüzden tek tık güncelleme desteğiyle nasıl yayınlanacağını anlatır.

---

## 1. Sunucu Gereksinimleri
- **İşletim Sistemi:** Ubuntu 22.04 / 24.04 + Coolify v4
- **RAM:** En az **2 GB** (4 yıllık Parquet backtest ve `numba` için tercihen 4 GB veya +2 GB swap)
- **Disk:** En az 5 GB boş alan (Docker katman cache + kalıcı `/app/data` volume)

---

## 2. Coolify’da Uygulamayı Oluşturma

1. Coolify panelinde **Projects → + New Resource → Private Repository (with GitHub App)** seçin.
2. Repo olarak `oguzgokyar/Mumcu-v2` ve dal olarak **`master`** seçin.
3. **Build Pack:** `Dockerfile`
4. **Base Directory:** `/` (kök dizin)
5. **Dockerfile Location:** `/Dockerfile`
6. **Ports Exposes:** `8000`
7. **Domain:** Kendi alan adınızı yazın (ör. `https://smc.alanadiniz.com`).

> **Önemli (Tek `master` dalı için):**
> **Configuration → General / Advanced** altında **Auto Deploy** seçeneğini **KAPALI** tutun.
> Böylece farklı PC’lerde çalışırken yarım kalan kodları `master`’a güvenle pushlayabilirsiniz; yalnızca siz hazır olduğunuzda Coolify’dan veya SMC Studio **Ayarlar** sayfasından tek tıkla canlıyı güncellersiniz.

---

## 3. Kalıcı Depolama (Persistent Storage) — ZORUNLU

Her yeni deploy konteyner dosya sistemini sıfırlar. Canlı Paper Otopilot işlemleri, ayarlar, 4 yıllık arşiv güncellemeleri ve özel stratejilerin kaybolmaması için:

1. **Configuration → Storages → + Add → Volume Mount**
2. **Name:** `smc-studio-data`
3. **Destination Path (Konteyner İçi Yol):** `/app/data`

İlk açılışta `docker-entrypoint.sh`, `/app/data/historical` boşsa repodaki başlangıç 4 yıllık Parquet arşivini otomatik olarak kalıcı diske kopyalar. Sonraki güncellemelerde verileriniz korunur.

---

## 4. Sağlık Kontrolü (Healthcheck)

**Configuration → Healthcheck** bölümünde:
- **Enabled:** Açık
- **Method:** `GET`
- **Path:** `/api/v1/health`
- **Port:** `8000`
- **Interval:** `30` sn, **Start Period:** `25` sn

Yeni sürüm sağlık kontrolünü geçemediği sürece Coolify eski canlı konteyneri kapatmaz.

---

## 5. Ortam Değişkenleri (Environment Variables)

**Configuration → Environment Variables** sekmesine aşağıdaki değişkenleri ekleyin (gizli anahtarlar asla Git’e veya DB’ye kaydedilmez):

| Değişken | Zorunlu? | Açıklama |
|---|---|---|
| `SMC_AUTH_USER` | Önerilen* | Uygulama içi Basic Auth kullanıcı adı. |
| `SMC_AUTH_PASSWORD` | Önerilen* | Uygulama içi Basic Auth güçlü parolası (`/api/v1/health` açık kalır). |
| `SMC_GITHUB_REPO` | Güncelleme için | Örn: `oguzgokyar/Mumcu-v2` |
| `SMC_GITHUB_BRANCH` | Güncelleme için | `master` |
| `SMC_GITHUB_TOKEN` | Private repo için | GitHub Fine-Grained PAT (yalnızca ilgili repo + **Contents: Read-only**). |
| `COOLIFY_DEPLOY_WEBHOOK_URL` | Tek tık deploy için | Coolify → Uygulama → **Webhooks → Manual Git Webhook** URL’si. |
| `COOLIFY_API_TOKEN` | Coolify v4 için | Coolify → **Keys & Tokens → API Tokens** (Deploy yetkili). |
| `SMC_CORS_ORIGINS` | Opsiyonel | Farklı domainden API erişimi gerekiyorsa virgülle ayırın. |

*\*Eğer domaininizi zaten **Coolify/Traefik Basic Auth** veya **Cloudflare Zero Trust Access** ile koruyorsanız `SMC_AUTH_USER` / `SMC_AUTH_PASSWORD` boş bırakabilirsiniz. İkisinden biri mutlaka aktif olmalıdır (özel strateji ekranı Python kodu çalıştırır).*

> **Build-time Sürüm Kimliği:** Coolify `SOURCE_COMMIT` build argümanını otomatik geçirir; böylece **Ayarlar** sayfası çalışan commit hash’ini otomatik bilir.

---

## 6. Günlük Çalışma & Güncelleme Akışı

1. **PC-1 / PC-2’de geliştirme:**
   ```powershell
   git pull
   # geliştirme & pytest
   git add .
   git commit -m "yeni özellik"
   git push origin master
   ```
2. **VPS’i Güncelleme:**
   - SMC Studio → **Ayarlar** sekmesi → **"GitHub’ı Kontrol Et"** → yeni commitleri görün → **"VPS’i Güncelle (Coolify)"** butonuna basın (veya Coolify panelinden **Deploy** deyin).
   - Docker katman önbelleği sayesinde yalnızca kod değiştiğinde güncelleme genelde **15–40 saniye** sürer.
   - Yeni sürüm yayına alındığında Ayarlar sayfası bunu otomatik algılayıp **"Sayfayı Yenile"** uyarısı gösterir.
3. **Veritabanı Yedekleme & PC ↔ VPS Ayar Taşıma:**
   - **Ayarlar → SQLite Yedeği İndir (.db)** ile tutarlı canlı yedeği istediğiniz zaman indirebilirsiniz.
   - **Ayarlar → Ayarları Dışa/İçe Aktar (.json)** ile watchlist, strateji varsayılanları ve otopilot ayarlarını VPS ile PC arasında temizce taşıyabilirsiniz.
