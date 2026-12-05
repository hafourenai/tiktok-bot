# Honey Assistant — Bot Telegram Multifungsi

Bot Telegram pribadi untuk utilitas produktivitas: downloader media, Discord Voice Monitor,
prakiraan cuaca BMKG, konversi dokumen, berita (opsional), dan riset web/scraper (opsional).

## Persyaratan

- Python 3.10 atau lebih baru
- Node.js dan FFmpeg untuk jalur downloader tertentu
- Token bot Telegram dan ID Telegram pemilik
- Opsional: token bot Discord dan ID server Discord untuk Discord Voice Monitor
- Opsional: `llama-server` lokal untuk ringkasan AI berita

## Instalasi

```bash
python -m venv .venv
# Linux/macOS
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
npm ci
```

Salin template konfigurasi, lalu isi nilai yang diperlukan:

```bash
cp .env.example .env
```

Isi konfigurasi minimum pada `.env`:

```dotenv
TELEGRAM_BOT_TOKEN=token_dari_botfather
ALLOWED_TELEGRAM_USER_ID=id_telegram_pemilik
TIMEZONE=Asia/Jakarta
```

Tambahkan `DISCORD_BOT_TOKEN` dan `DISCORD_GUILD_ID` jika Discord Voice Monitor digunakan.
Pengaturan fitur berita dan scraper dapat diaktifkan/nonaktifkan melalui `NEWS_ENABLED`
dan `SCRAPER_ENABLED`. Lihat `NEWS_SKILL_README.md` untuk konfigurasi berita dan LLM.

## Memperbarui di Termux

Setelah repository di-clone dan `.env` sudah dikonfigurasi, pembaruan berikutnya dapat dilakukan dengan:

```bash
bash update_termux.sh
```

Skrip akan mengambil perubahan Git dengan `git pull --ff-only`, lalu memasang/memperbarui dependency Python dan Node.js. Skrip berhenti jika ada perubahan tracked lokal agar tidak menimpa pekerjaan Anda; `.env` dan data lokal tidak diubah. Jika perlu, pasang Git, Python, Node.js, dan compiler di Termux terlebih dahulu (`pkg install git python nodejs-lts clang`).

## Menjalankan bot

```bash
source .venv/bin/activate
python bot.py
```

Bot hanya mengizinkan akun pemilik yang dikonfigurasi dan chat pribadi. Gunakan `/start` atau `/help` untuk melihat skill dan command yang tersedia.

## Layanan yang tersedia

- **Downloader** — unduh media TikTok, YouTube, dan Instagram; termasuk `/stalk` untuk profil TikTok.
- **Discord Voice** — statistik aktivitas voice, riwayat, ekspor, dan pengelolaan penyimpanan.
- **Cuaca BMKG** — prakiraan cuaca melalui GPS atau pemilihan wilayah manual.
- **Converter** — konversi dokumen dan gambar; beberapa format memerlukan aplikasi sistem tambahan.
- **Berita** — berita terbaru dengan ringkasan; hanya muncul jika `NEWS_ENABLED=true` dan modul berhasil dimuat.
- **Riset & Scraper** - gunakan `/scrape tempat makan sekitaran Depok` untuk pencarian tempat melalui web publik dan tautan Google Maps; gunakan `/scrape https://...` untuk membedah satu halaman. Hanya aktif jika `SCRAPER_ENABLED=true`.
  Jika DuckDuckGo diblokir ISP, aktifkan proxy Tor melalui `USE_TOR_PROXY=true`; lihat [panduan Tor scraper](docs/scraper-tor.md).

## Pencarian tempat gratis

Gunakan `/scrape tempat makan sekitaran Depok` atau `/scrape coffee shop di Beji, Depok`.
Bot memakai pencarian web publik (DuckDuckGo), tanpa API berbayar atau scraping langsung Google Maps.
Maksimal lima kandidat/referensi ditampilkan terpisah dengan sumber masing-masing.
Alamat, jam buka, harga, dan rating hanya diambil dari satu entitas tempat terstruktur
pada halaman terkait; halaman daftar atau yang gagal dibaca ditandai sebagai referensi web.
Data tidak digabung antar-tempat, tetapi relevansi lokasi dan keterkiniannya belum terjamin.
Rating berasal dari situs sumber, bukan otomatis Google. Tautan Maps hanya membuka pencarian,
bukan konfirmasi lokasi. Jika mesin pencari memblokir akses, bot melaporkan kegagalan tanpa melewati CAPTCHA.
`/scrape` memakai seluruh teks perintah sebagai kueri, tanpa memotong lokasi atau
menambahkan kota default. Contoh: `/scrape kuliner di margonda depok` mencari
`kuliner di margonda depok`; `/scrape coffee shop di Tokyo` mencari sesuai teks itu.
Tanpa lokasi, pencarian tetap umum. Aturan ini juga berlaku untuk input lewat tombol.
Pengaturan lama `SCRAPER_DEFAULT_CITY` tidak lagi disisipkan ke kueri.
`/riset` tetap untuk riset topik/nama spesifik, tanpa kota default; tambahkan konteks
secara eksplisit dengan `/riset Depok | Nama Tempat` atau format `kota: Depok`.

### Penggunaan di Termux

Pencarian tempat menggunakan HTTP dan parser HTML Python, tanpa Chrome/Selenium,
API key berbayar, atau akses root. Tidak ada dependency baru untuk pencarian ini.
Simpan clone repository di direktori home Termux (`~/`), bukan shared storage Android,
agar virtual environment dapat bekerja dengan benar.

```bash
bash update_termux.sh
source .venv/bin/activate
python bot.py
```

Pastikan `SCRAPER_ENABLED=true` di `.env`. Uji di Telegram dengan
`/scrape tempat makan sekitaran Depok`. Pencarian tetap bergantung pada jaringan
dan pembatasan mesin pencari; CAPTCHA atau HTTP 429 tidak akan diterobos.
Android dapat menghentikan proses di latar belakang; atur pembatasan baterai Termux
sesuai kebutuhan. Updater tidak mengganti pip bawaan Termux melalui `pip install --upgrade pip`.
Skill lain (misalnya konversi Office) mungkin membutuhkan executable tambahan dan
tidak otomatis kompatibel hanya karena pencarian tempat dapat dijalankan.

## Pemeriksaan dan pengujian

```bash
python check_environment.py
python -m pytest
```

Pemeriksaan lingkungan melaporkan dependensi dan executable sistem yang dibutuhkan. Beberapa
fitur converter juga memerlukan LibreOffice, Poppler, atau Tesseract; ketersediaannya bersifat
opsional sesuai jalur konversi yang digunakan.

## Dokumentasi tambahan

- `NEWS_SKILL_README.md` — konfigurasi, penggunaan, dan batasan fitur berita.
- `docs/converter.md` — detail converter.
- `docs/resolver.md` — detail resolusi wilayah BMKG.

## Catatan keamanan

Jangan commit `.env`, token, session, atau database yang berisi data pengguna. Simpan kredensial
pada environment server dan batasi akses bot hanya kepada pemilik yang berwenang.
