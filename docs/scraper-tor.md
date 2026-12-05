# Scraper melalui Tor (Termux/Linux)

`/riset`, pencarian tempat, dan `/scrape` menggunakan HTTPX dengan SOCKS5.
Validasi hostname menggunakan ekstensi Tor SOCKS `RESOLVE`; request HTTP/HTTPS
mengirim hostname ke proxy dengan `socks5h`. DNS tujuan tidak memakai resolver ISP.

## Instalasi

Jalankan dari direktori project yang berisi `bot.py` (aktifkan virtualenv jika digunakan):

```bash
# Termux
pkg install tor curl
# Debian/Ubuntu: sudo apt install tor curl
python -m pip install -r requirements.txt
python -m pip check
```

Edit `.env` yang sudah ada, tambahkan atau ubah:

```dotenv
USE_TOR_PROXY=true
TOR_PROXY_URL=socks5h://127.0.0.1:9050
SCRAPER_HTTP_TIMEOUT_SECONDS=30
SCRAPER_TOTAL_TIMEOUT_SECONDS=180
```

Proxy harus merupakan Tor SOCKS lokal tanpa autentikasi, menggunakan IP loopback
dan port eksplisit. SOCKS generik belum tentu mendukung ekstensi `RESOLVE`.
Biarkan opsi Tor `ClientRejectInternalAddresses 1` aktif (default Tor):
validasi DNS sebelum request tidak mengunci alamat IP koneksi berikutnya.
Jangan mengubahnya menjadi `0`.

```bash
tor &
```

Tunggu log `Bootstrapped 100%`. Jika Tor sudah dijalankan sebagai service di port
9050, gunakan service tersebut tanpa menjalankan instance kedua.

```bash
curl --proxy socks5h://127.0.0.1:9050 https://check.torproject.org/api/ip
python bot.py
```

Hasil pemeriksaan diharapkan memuat `"IsTor": true`. Uji `/riset cafe Bandung`
dan `/scrape https://example.com`. Jika Tor mati, bot menampilkan instruksi
`tor &`; tidak ada fallback ke jaringan langsung. CAPTCHA/HTTP 429 DuckDuckGo
tetap dapat terjadi melalui exit Tor.

Untuk menonaktifkan, set `USE_TOR_PROXY=false` lalu restart bot. Default adalah
nonaktif. Konfigurasi hanya diterapkan pada scraper; pengaturan proxy environment
tidak digunakan oleh client scraper.

## Verifikasi pengembangan

```bash
python -m pip install -r requirements-dev.txt
python -m pytest tests/test_scraper.py tests/test_scraper_tor.py -q
python -m pytest -q
```

Tes Tor memakai server SOCKS lokal dan tidak memerlukan layanan Tor/internet.
HTTPX memerlukan extra `[socks]` (backend `socksio`); `PySocks` turut tersedia.
Pin `python-telegram-bot` diperbarui ke 21.11.1 agar kompatibel dengan HTTPX 0.28.
