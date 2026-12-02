from telegram import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup


def menu_content(section: str):
    back = [InlineKeyboardButton("🔙 Kembali ke menu utama", callback_data="menu:home")]
    if section == "downloader":
        text = (
            "📥 <b>Media Downloader & Stalker</b>\n\n"
            "• Kirim link <b>TikTok</b> atau <b>YouTube</b> untuk unduh video (pilihan Kualitas Biasa / HD).\n"
            "• Kirim link <b>Instagram</b> (post/reel) untuk unduh foto atau video. Carousel: item pertama saja.\n"
            "• Instagram membutuhkan akun yang dikonfigurasi di server; login dapat terkena verifikasi atau rate limit.\n"
            "• <code>/stalk [username]</code> — intip profil publik TikTok."
        )
        rows = [back]
    elif section == "discord":
        text = (
            "🎙️ <b>Discord Voice Monitor</b>\n\n"
            "Pantau log dan statistik aktivitas channel suara server Discord Anda.\n\n"
            "<b>Perintah Cepat:</b>\n"
            "• <code>/stats</code> — ringkasan total aktivitas\n"
            "• <code>/today</code> — rekap aktivitas hari ini\n"
            "• <code>/history [hari]</code> — riwayat aktivitas (cth: /history 7)\n"
            "• <code>/export</code> — unduh laporan bulanan (Excel .xlsx)\n"
            "• <code>/storage</code> — status penggunaan database"
        )
        rows = [
            [InlineKeyboardButton("📊 Statistik", callback_data="action:stats"),
             InlineKeyboardButton("📅 Hari Ini", callback_data="action:today")],
            [InlineKeyboardButton("📈 Riwayat 7 Hari", callback_data="action:history"),
             InlineKeyboardButton("📑 Export Excel", callback_data="action:export")],
            [InlineKeyboardButton("💾 Info Storage", callback_data="action:storage")],
            back,
        ]
    elif section == "cuaca":
        text = (
            "🌤️ <b>Prakiraan Cuaca Indonesia (BMKG)</b>\n\n"
            "Dapatkan kartu prakiraan cuaca visual resmi BMKG hingga tingkat kelurahan/desa.\n\n"
            "• <b>Via GPS:</b> Tekan tombol di bawah untuk meminta tombol share lokasi.\n"
            "• <b>Via Manual:</b> Pilih provinsi, kota, kecamatan, dan kelurahan secara bertahap.\n"
            "• <code>/batal</code> — batalkan sesi pencarian cuaca kapan saja."
        )
        rows = [
            [InlineKeyboardButton("📍 Kirim Lokasi GPS", callback_data="action:cuaca"),
             InlineKeyboardButton("🏛️ Input Wilayah Manual", callback_data="action:cuaca_manual")],
            back
        ]
    elif section == "converter":
        text = (
            "📑 <b>Document & File Converter Hub</b>\n\n"
            "Gunakan web converter untuk konversi di browser, atau kirim file ke bot untuk format berikut:\n\n"
            "<b>Format yang Didukung:</b>\n"
            "• <b>PDF ➔</b> Word (.docx), Excel (.xlsx), PowerPoint (.pptx), Gambar (.png)\n"
            "• <b>PDF ➔</b> Kompres ukuran (ringan, sedang, tinggi; perlu Ghostscript di server)\n"
            "• <b>Word (.docx) ➔</b> PDF (.pdf)\n"
            "• <b>Excel (.xlsx) ➔</b> PDF (.pdf)\n"
            "• <b>Foto / Gambar (JPG/PNG) ➔</b> PDF (.pdf)\n\n"
            "💡 <i>Cukup kirimkan dokumen/file apa saja ke chat ini, bot akan memberikan tombol pilihan konversi!</i>"
        )
        rows = [
            [InlineKeyboardButton("Buka Web Converter ↗", url="https://converter-web-orcin.vercel.app")],
            back,
        ]
    elif section == "berita":
        text = (
            "📰 <b>Berita Terbaru</b>\n\n"
            "Dapatkan berita terkini dari sumber nasional dan internasional, dengan ringkasan AI.\n\n"
            "<b>Perintah:</b>\n"
            "• <code>/berita</code> — berita terbaru semua kategori\n"
            "• <code>/berita nasional</code> — berita nasional\n"
            "• <code>/berita internasional</code> — berita internasional\n"
            "• <code>/berita teknologi</code> — berita teknologi\n"
            "• <code>/berita ekonomi</code> — berita ekonomi\n"
            "• <code>/berita politik</code> — berita politik\n"
            "• <code>/berita olahraga</code> — berita olahraga\n\n"
            "Sumber: ANTARA News, CNN Indonesia, dan The Guardian untuk kategori internasional."
        )
        rows = [back]
    elif section == "scraper":
        text = (
            "🔎 <b>Riset Tempat &amp; Web Scraper</b>\n\n"
            "Cari info tempat/kuliner/produk secara paralel atau bedah halaman web langsung "
            "(ekstraksi deterministik JSON-LD, OpenGraph, alamat, jam buka, harga &amp; rating).\n\n"
            "<b>Perintah:</b>\n"
            "• <code>/riset [kota | ] target</code> — riset multi-sumber (bisa multi-baris)\n"
            "• <code>/scrape &lt;url&gt;</code> — ekstrak 1 halaman web langsung\n"
            "• <code>/scrape_history [jumlah]</code> — lihat riwayat tersimpan\n"
            "• <code>/scrape_export [csv|json]</code> — unduh file hasil scraping\n"
            "• <code>/scrape_clear</code> — hapus seluruh riwayat database\n"
            "• <code>/batal</code> — batalkan mode input interaktif"
        )
        rows = [
            [InlineKeyboardButton("🔍 Riset Tempat", callback_data="scraper:prompt_research"),
             InlineKeyboardButton("🌐 Bedah URL", callback_data="scraper:prompt_direct")],
            [InlineKeyboardButton("🕘 Riwayat", callback_data="scraper:history"),
             InlineKeyboardButton("🗑️ Hapus Riwayat", callback_data="scraper:clear")],
            [InlineKeyboardButton("📤 Export CSV", callback_data="scraper:export_csv"),
             InlineKeyboardButton("📦 Export JSON", callback_data="scraper:export_json")],
            back,
        ]
    else:  # home
        text = (
            "✨ <b>Honey Assistant</b>\n\n"
            "Silakan pilih layanan yang ingin Anda gunakan:\n"
        )
        rows = [
            [InlineKeyboardButton("📥 Downloader", callback_data="menu:downloader")],
            [InlineKeyboardButton("🎙️ Discord Voice", callback_data="menu:discord")],
            [InlineKeyboardButton("🌤️ Cuaca", callback_data="menu:cuaca")],
            [InlineKeyboardButton("📑 Converter", callback_data="menu:converter")],
            [InlineKeyboardButton("📰 Berita", callback_data="menu:berita")],
            [InlineKeyboardButton("🔎 Riset & Scraper", callback_data="menu:scraper")],
        ]
    return text, InlineKeyboardMarkup(rows)


def menu_commands(section: str):
    commands = [BotCommand("menu", "Menu utama bot")]
    if section == "downloader":
        commands += [BotCommand("stalk", "Lihat profil TikTok")]
    elif section == "discord":
        commands += [BotCommand(name, label) for name, label in [
            ("stats", "Statistik voice"), ("today", "Aktivitas hari ini"),
            ("history", "Riwayat aktivitas"), ("export", "Export Excel"),
            ("storage", "Informasi penyimpanan"), ("delete", "Hapus riwayat"),
            ("confirm_delete", "Konfirmasi hapus riwayat"),
        ]]
    elif section == "cuaca":
        commands += [BotCommand("cuaca", "Prakiraan BMKG via GPS"),
                     BotCommand("cuaca_manual", "Prakiraan BMKG via nama wilayah"),
                     BotCommand("batal", "Batalkan sesi cuaca")]
    elif section == "converter":
        commands += [BotCommand("converter", "Panduan konversi dokumen")]
    elif section == "berita":
        commands += [BotCommand("berita", "Berita terbaru")]
    elif section == "scraper":
        commands += [
            BotCommand("riset", "Riset tempat multi-sumber"),
            BotCommand("scrape", "Bedah 1 URL langsung"),
            BotCommand("scrape_history", "Riwayat scraping"),
            BotCommand("scrape_export", "Export hasil scraping (CSV/JSON)"),
            BotCommand("scrape_clear", "Hapus riwayat scraping"),
            BotCommand("batal", "Batalkan input scraper"),
        ]
    else:
        commands += [
            BotCommand("downloader", "Menu Downloader"),
            BotCommand("discord", "Menu Discord"),
            BotCommand("cuaca", "Prakiraan cuaca BMKG"),
            BotCommand("converter", "Menu Converter dokumen"),
            BotCommand("berita", "Menu Berita terbaru"),
            BotCommand("scraper", "Menu Riset & Web Scraper"),
        ]
    return commands + [BotCommand("help", "Bantuan menu aktif")]
