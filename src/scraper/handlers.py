"""Telegram command, callback, and prompt handlers for Web Scraper Skill."""
import asyncio
import html
import io
import logging
import re
import time
from typing import Optional
from urllib.parse import quote_plus

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from src.scraper.models import ScrapeRecord
from src.scraper.security import ScraperError

logger = logging.getLogger(__name__)

MAX_MESSAGE_LENGTH = 4096
SCRAPER_PROMPT_TTL = 300


def _message_from(update: Update):
    if getattr(update, "effective_message", None) is not None:
        return update.effective_message
    query = getattr(update, "callback_query", None)
    return getattr(query, "message", None) if query is not None else None


def _clip(value: str, limit: int) -> str:
    clean = re.sub(r"\s+", " ", (value or "")).strip()
    if len(clean) <= limit:
        return clean
    return clean[: max(0, limit - 1)].rstrip() + "…"


def extract_command_body(text: str, command: str) -> str:
    """Extract raw argument text after `/command`, preserving newlines for batch input."""
    pattern = re.compile(rf"^/{re.escape(command)}(?:@\w+)?(?:\s+(.*))?$", re.IGNORECASE | re.DOTALL)
    match = pattern.match((text or "").strip())
    if not match:
        return ""
    return (match.group(1) or "").strip()


def parse_place_query(raw_text: str, default_city: str = "Bandung") -> tuple[str, str]:
    """Split a natural-language place query into a search target and city context.

    Examples: ``tempat makan sekitaran Depok`` -> ("tempat makan", "Depok")
    and ``coffee shop di Beji, Depok`` -> ("coffee shop", "Beji, Depok").
    """
    query = re.sub(r"\s+", " ", (raw_text or "").strip())
    if not query:
        return "", (default_city or "Bandung").strip()
    match = re.match(r"^(.*?)(?:\s+(?:di|sekitar(?:an)?|area)\s+)(.+)$", query, re.IGNORECASE)
    if not match:
        return query, (default_city or "Bandung").strip()
    target, city = match.group(1).strip(" ,"), match.group(2).strip(" ,")
    return target or query, city or (default_city or "Bandung").strip()


def is_web_url(value: str) -> bool:
    return bool(re.match(r"^https?://[^\s]+$", (value or "").strip(), re.IGNORECASE))


def parse_research_input(raw_text: str, default_city: str = "Bandung") -> tuple[str, list[str]]:
    """
    Parse target list and optional city context from single-line or multi-line text.

    Supported formats:
    - `BMB Canteen` -> (default_city, ["BMB Canteen"])
    - `Jakarta | Kopi Tuku` -> ("Jakarta", ["Kopi Tuku"])
    - `kota: Yogyakarta\\nGudeg Yu Djum\\nTempo Gelato` -> ("Yogyakarta", ["Gudeg Yu Djum", "Tempo Gelato"])
    """
    lines = [line.strip() for line in (raw_text or "").splitlines() if line.strip()]
    city = (default_city or "Bandung").strip()
    targets: list[str] = []

    if not lines:
        return city, targets

    first = lines[0]
    city_prefix = re.match(r"^(?:kota|city)\s*:\s*(.+)$", first, re.IGNORECASE)
    if city_prefix:
        parsed_city = city_prefix.group(1).strip()
        if parsed_city:
            city = parsed_city
        candidates = lines[1:]
    elif "|" in first:
        left, right = first.split("|", 1)
        if left.strip():
            city = left.strip()
        candidates = ([right.strip()] if right.strip() else []) + lines[1:]
    else:
        candidates = lines

    seen: set[str] = set()
    for item in candidates:
        key = item.casefold()
        if item and key not in seen:
            seen.add(key)
            targets.append(item)

    return city, targets


def format_scrape_record(record: ScrapeRecord, index: Optional[int] = None) -> str:
    """Format one ScrapeRecord safely for Telegram HTML parse mode."""
    prefix = f"{index}. " if index is not None else ""
    title = html.escape(_clip(record.target_name or "Tanpa Judul", 140))
    category = html.escape(_clip(record.category or "Umum", 60))
    address = html.escape(_clip(record.address or "-", 200))
    hours = html.escape(_clip(record.opening_hours or "-", 140))
    price = html.escape(_clip(record.price_range or "-", 160))
    rating = html.escape(_clip(record.rating or "-", 60))
    highlights = html.escape(_clip(record.highlights or "-", 350))

    lines = [
        f"<b>{prefix}{title}</b> <i>({category})</i>",
        f"📍 <b>Alamat:</b> {address}",
        f"🕒 <b>Jam Buka:</b> {hours}",
        f"💰 <b>Harga:</b> {price}",
    ]
    if record.rating and record.rating != "-":
        lines.append(f"⭐ <b>Rating:</b> {rating}")
    lines.append(f"📝 <b>Ringkasan:</b> {highlights}")

    map_query = quote_plus(" ".join(
        part for part in (record.target_name, record.category, record.address)
        if part and part != "-"
    ))
    lines.append(
        f'[Maps] <a href="https://www.google.com/maps/search/?api=1&amp;query={map_query}">Buka di Google Maps</a>'
    )

    url = (record.source_url or "").strip()
    if url.startswith(("http://", "https://")):
        safe_url = html.escape(url, quote=True)
        link_label = html.escape(_clip(record.source_title or "Sumber web", 80))
        lines.append(f'[Sumber] <a href="{safe_url}">{link_label}</a>')

    return "\n".join(lines)


def split_message(text: str, max_length: int = MAX_MESSAGE_LENGTH) -> list[str]:
    """Split long HTML-formatted message into Telegram-safe chunks."""
    if len(text) <= max_length:
        return [text]

    messages: list[str] = []
    current = ""
    for part in text.split("\n\n"):
        if len(part) > max_length:
            if current:
                messages.append(current)
                current = ""
            messages.extend(
                part[idx : idx + max_length]
                for idx in range(0, len(part), max_length)
            )
            continue
        if len(current) + len(part) + 2 > max_length:
            if current:
                messages.append(current)
            current = part
        else:
            current = f"{current}\n\n{part}" if current else part
    if current:
        messages.append(current)
    return messages


def _get_service(context: ContextTypes.DEFAULT_TYPE):
    return context.application.bot_data.get("scraper_service")


def _start_prompt(context: ContextTypes.DEFAULT_TYPE, mode: str) -> None:
    context.user_data.pop("weather_request", None)
    context.user_data.pop("weather_manual", None)
    context.user_data["scraper_prompt"] = {"mode": mode, "started": time.time()}


async def _send_research_prompt_instructions(message, context: ContextTypes.DEFAULT_TYPE) -> None:
    max_batch = context.application.bot_data.get("scraper_max_batch_targets", 5)
    default_city = context.application.bot_data.get("scraper_default_city", "Bandung")
    _start_prompt(context, "research")
    await message.reply_text(
        "🔍 <b>Mode Riset Multi-Sumber</b>\n\n"
        f"Kirim 1 sampai {max_batch} nama tempat/kuliner/produk (1 per baris).\n"
        f"Kota default: <b>{html.escape(default_city)}</b>.\n\n"
        "<b>Contoh:</b>\n"
        "<code>BMB Canteen</code>\n"
        "<code>Jakarta | Kopi Tuku</code>\n"
        "<code>kota: Yogyakarta\nGudeg Yu Djum\nTempo Gelato</code>\n\n"
        "Kirim /batal untuk membatalkan · berlaku 5 menit.",
        parse_mode=ParseMode.HTML,
    )


async def _send_direct_prompt_instructions(message, context: ContextTypes.DEFAULT_TYPE) -> None:
    _start_prompt(context, "direct")
    await message.reply_text(
        "<b>Cari Tempat atau Bedah URL</b>\n\n"
        "Kirim <code>tempat makan sekitaran Depok</code> atau URL publik.\n"
        "Kandidat ditampilkan terpisah dengan sumber dan tautan pencarian Maps.\n"
        "Alamat, rating, harga, dan jam buka belum tentu terbaru atau terverifikasi.\n\n"
        "Kirim /batal untuk membatalkan · berlaku 5 menit.",
        parse_mode=ParseMode.HTML,
    )


async def _run_research_flow(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    raw_input: str,
    *,
    place_search: bool = False,
) -> None:
    message = _message_from(update)
    if message is None:
        return

    service = _get_service(context)
    if not service:
        await message.reply_text("❌ Layanan web scraper sedang tidak tersedia.")
        return

    default_city = context.application.bot_data.get("scraper_default_city", getattr(service, "default_city", "Bandung"))
    max_batch = max(1, int(context.application.bot_data.get("scraper_max_batch_targets", 5)))
    total_timeout = float(context.application.bot_data.get("scraper_total_timeout", 90))

    city, targets = parse_research_input(raw_input, default_city=default_city)
    if not targets:
        await message.reply_text(
            "⚠️ Target riset kosong. Gunakan <code>/riset Nama Tempat</code> atau <code>/riset Kota | Nama Tempat</code>.",
            parse_mode=ParseMode.HTML,
        )
        return

    truncated_note = ""
    if len(targets) > max_batch:
        targets = targets[:max_batch]
        truncated_note = f"\n<i>(Dibatasi maksimal {max_batch} target per permintaan.)</i>"

    chat_id = update.effective_chat.id if update.effective_chat else 0
    active_chats = context.application.bot_data.setdefault("scraper_active_chats", set())
    if chat_id in active_chats:
        await message.reply_text("⏳ Permintaan scraping sebelumnya masih diproses. Tunggu hingga selesai.")
        return

    active_chats.add(chat_id)
    status = await message.reply_text(
        f"⏳ Memulai riset untuk <b>{len(targets)}</b> target ({html.escape(city)})...{truncated_note}",
        parse_mode=ParseMode.HTML,
    )

    records: list[ScrapeRecord] = []
    errors: list[tuple[str, str]] = []
    try:
        async def execute_batch() -> None:
            for idx, target in enumerate(targets, 1):
                if len(targets) > 1:
                    try:
                        await status.edit_text(
                            f"🔍 [{idx}/{len(targets)}] Meriset <b>{html.escape(target)}</b> ({html.escape(city)})...",
                            parse_mode=ParseMode.HTML,
                        )
                    except TelegramError:
                        pass
                try:
                    if place_search:
                        records.extend(await service.search_places(target, city))
                    else:
                        rec = await service.research_target(target, city_context=city)
                        records.append(rec)
                except ScraperError as exc:
                    errors.append((target, str(exc)))
                except Exception as exc:
                    logger.exception("Research failed for target %s", target)
                    errors.append((target, f"Terjadi kesalahan ({type(exc).__name__})"))

        await asyncio.wait_for(execute_batch(), timeout=total_timeout)

        blocks: list[str] = []
        if records:
            heading = f"🔎 <b>Hasil Riset ({html.escape(city)})</b>"
            blocks.append(heading)
            if place_search:
                blocks.append(
                    "Kandidat dan referensi web, bukan daftar tempat terverifikasi. "
                    "Data hanya berasal dari sumber masing-masing; rating bukan otomatis rating Google. "
                    "Tautan Maps adalah pencarian, bukan lokasi yang sudah dikonfirmasi."
                )
            for idx, rec in enumerate(records, 1):
                blocks.append(format_scrape_record(rec, index=idx if len(records) > 1 else None))

        if errors:
            err_lines = ["⚠️ <b>Sebagian target gagal diproses:</b>" if records else "❌ <b>Riset gagal:</b>"]
            for target, reason in errors:
                err_lines.append(f"• <b>{html.escape(target)}</b>: {html.escape(reason)}")
            blocks.append("\n".join(err_lines))

        full_text = "\n\n".join(blocks) if blocks else "❌ Tidak ada hasil riset yang dapat ditampilkan."
        for chunk in split_message(full_text):
            await message.reply_text(
                chunk,
                parse_mode=ParseMode.HTML,
                disable_web_page_preview=True,
            )

        try:
            await status.delete()
        except TelegramError:
            pass
    except asyncio.TimeoutError:
        partial_notice = ""
        if records:
            partial_text = "\n\n".join(
                ["🔎 <b>Hasil Riset Parsial (sebelum batas waktu)</b>"]
                + [format_scrape_record(rec, index=i) for i, rec in enumerate(records, 1)]
            )
            for chunk in split_message(partial_text):
                await message.reply_text(
                    chunk,
                    parse_mode=ParseMode.HTML,
                    disable_web_page_preview=True,
                )
            partial_notice = f"\n{len(records)} target sebelumnya sudah tersimpan di riwayat."
        try:
            await status.edit_text(
                f"⏱️ <b>Waktu riset habis.</b>{partial_notice}",
                parse_mode=ParseMode.HTML,
            )
        except TelegramError:
            pass
    except Exception:
        logger.exception("Unexpected error in research flow")
        try:
            await status.edit_text("❌ Terjadi kesalahan saat memproses riset.")
        except TelegramError:
            pass
    finally:
        active_chats.discard(chat_id)


async def _run_direct_scrape_flow(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    raw_url: str,
) -> None:
    message = _message_from(update)
    if message is None:
        return

    service = _get_service(context)
    if not service:
        await message.reply_text("❌ Layanan web scraper sedang tidak tersedia.")
        return

    url = (raw_url or "").strip().split()[0] if (raw_url or "").strip() else ""
    if not url:
        await message.reply_text(
            "⚠️ URL kosong. Gunakan <code>/scrape https://contoh.com</code>.",
            parse_mode=ParseMode.HTML,
        )
        return

    total_timeout = float(context.application.bot_data.get("scraper_total_timeout", 90))
    chat_id = update.effective_chat.id if update.effective_chat else 0
    active_chats = context.application.bot_data.setdefault("scraper_active_chats", set())
    if chat_id in active_chats:
        await message.reply_text("⏳ Permintaan scraping sebelumnya masih diproses. Tunggu hingga selesai.")
        return

    active_chats.add(chat_id)
    status = await message.reply_text(
        f"🌐 Membedah halaman <code>{html.escape(_clip(url, 120))}</code>...",
        parse_mode=ParseMode.HTML,
    )
    try:
        record = await asyncio.wait_for(service.scrape_direct_url(url), timeout=total_timeout)
        output = "🌐 <b>Hasil Ekstraksi URL</b>\n\n" + format_scrape_record(record)
        for chunk in split_message(output):
            await message.reply_text(
                chunk,
                parse_mode=ParseMode.HTML,
                disable_web_page_preview=True,
            )
        try:
            await status.delete()
        except TelegramError:
            pass
    except asyncio.TimeoutError:
        try:
            await status.edit_text("⏱️ <b>Waktu habis</b> saat mengambil halaman.", parse_mode=ParseMode.HTML)
        except TelegramError:
            pass
    except ScraperError as exc:
        try:
            await status.edit_text(f"❌ <b>Ekstraksi gagal:</b> {html.escape(str(exc))}", parse_mode=ParseMode.HTML)
        except TelegramError:
            pass
    except Exception:
        logger.exception("Direct scrape failed for %s", url)
        try:
            await status.edit_text("❌ Terjadi kesalahan saat membedah URL.")
        except TelegramError:
            pass
    finally:
        active_chats.discard(chat_id)


async def riset_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /riset [kota | ] <target> command."""
    message = _message_from(update)
    if message is None:
        return
    if not _get_service(context):
        await message.reply_text("❌ Layanan web scraper sedang tidak tersedia.")
        return

    raw_body = extract_command_body(message.text or "", "riset")
    if not raw_body:
        await _send_research_prompt_instructions(message, context)
        return

    context.user_data.pop("scraper_prompt", None)
    await _run_research_flow(update, context, raw_body)


async def scrape_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /scrape <public URL or natural-language place query> command."""
    message = _message_from(update)
    if message is None:
        return
    if not _get_service(context):
        await message.reply_text("❌ Layanan web scraper sedang tidak tersedia.")
        return

    raw_body = extract_command_body(message.text or "", "scrape")
    if not raw_body:
        await _send_direct_prompt_instructions(message, context)
        return

    context.user_data.pop("scraper_prompt", None)
    if is_web_url(raw_body):
        await _run_direct_scrape_flow(update, context, raw_body)
    else:
        target, city = parse_place_query(
            raw_body,
            default_city=context.application.bot_data.get("scraper_default_city", "Bandung"),
        )
        await _run_research_flow(update, context, f"{city} | {target}", place_search=True)


async def scrape_history_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /scrape_history [limit] command."""
    message = _message_from(update)
    if message is None:
        return
    service = _get_service(context)
    if not service:
        await message.reply_text("❌ Layanan web scraper sedang tidak tersedia.")
        return

    limit = 5
    args = getattr(context, "args", None) or []
    if args:
        try:
            limit = int(args[0])
            if not 1 <= limit <= 20:
                raise ValueError
        except ValueError:
            await message.reply_text("⚠️ Gunakan <code>/scrape_history 1</code> sampai <code>20</code>.", parse_mode=ParseMode.HTML)
            return

    records = await service.get_history(limit=limit)
    total = await service.count_records()
    if not records:
        await message.reply_text(
            "📭 Belum ada riwayat scraping tersimpan.\n"
            "Mulai dengan <code>/scrape tempat makan sekitaran Depok</code> atau <code>/scrape https://...</code>.",
            parse_mode=ParseMode.HTML,
        )
        return

    blocks = [f"🕘 <b>Riwayat Scraping ({len(records)} terbaru dari total {total})</b>"]
    for idx, rec in enumerate(records, 1):
        blocks.append(format_scrape_record(rec, index=idx))

    for chunk in split_message("\n\n".join(blocks)):
        await message.reply_text(
            chunk,
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )


async def scrape_export_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /scrape_export [csv|json] command."""
    message = _message_from(update)
    if message is None:
        return
    service = _get_service(context)
    if not service:
        await message.reply_text("❌ Layanan web scraper sedang tidak tersedia.")
        return

    args = getattr(context, "args", None) or []
    fmt = args[0].strip().lower() if args else "csv"
    if fmt not in {"csv", "json"}:
        await message.reply_text(
            "⚠️ Format export tidak dikenal. Gunakan <code>/scrape_export csv</code> atau <code>/scrape_export json</code>.",
            parse_mode=ParseMode.HTML,
        )
        return

    total = await service.count_records()
    if total == 0:
        await message.reply_text("📭 Belum ada riwayat scraping untuk di-export.")
        return

    if fmt == "json":
        payload = await service.export_json(limit=500)
        filename = "hasil_scrape.json"
    else:
        payload = await service.export_csv(limit=500)
        filename = "hasil_scrape.csv"

    buf = io.BytesIO(payload)
    buf.name = filename
    await message.reply_document(
        document=buf,
        filename=filename,
        caption=f"📤 Export riwayat scraping selesai ({total} data, format {fmt.upper()}).",
    )


async def scrape_clear_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /scrape_clear command with inline confirmation."""
    message = _message_from(update)
    if message is None:
        return
    service = _get_service(context)
    if not service:
        await message.reply_text("❌ Layanan web scraper sedang tidak tersedia.")
        return

    total = await service.count_records()
    if total == 0:
        await message.reply_text("📭 Riwayat scraping sudah kosong.")
        return

    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✅ Ya, Hapus Semua", callback_data="scraper:confirm_clear"),
                InlineKeyboardButton("❌ Batal", callback_data="scraper:cancel_clear"),
            ]
        ]
    )
    await message.reply_text(
        f"⚠️ <b>Konfirmasi Hapus Riwayat</b>\n\n"
        f"Anda akan menghapus seluruh <b>{total:,}</b> data riwayat scraping dari database lokal.\n"
        "Tindakan ini tidak dapat dibatalkan.",
        parse_mode=ParseMode.HTML,
        reply_markup=keyboard,
    )


async def scraper_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle inline buttons prefixed with `scraper:`."""
    query = update.callback_query
    if not query:
        return
    await query.answer()

    message = _message_from(update)
    service = _get_service(context)
    if not service:
        if message:
            await message.reply_text("❌ Layanan web scraper sedang dinonaktifkan.")
        return

    action = (query.data or "").split(":", 1)[1] if ":" in (query.data or "") else ""
    if action == "prompt_research":
        if message:
            await _send_research_prompt_instructions(message, context)
    elif action == "prompt_direct":
        if message:
            await _send_direct_prompt_instructions(message, context)
    elif action == "history":
        context.args = ["5"]
        await scrape_history_command(update, context)
    elif action == "export_csv":
        context.args = ["csv"]
        await scrape_export_command(update, context)
    elif action == "export_json":
        context.args = ["json"]
        await scrape_export_command(update, context)
    elif action == "clear":
        await scrape_clear_command(update, context)
    elif action == "confirm_clear":
        deleted = await service.clear_history()
        try:
            await query.edit_message_text(f"🗑️ {deleted:,} data riwayat scraping berhasil dihapus.")
        except TelegramError:
            pass
    elif action == "cancel_clear":
        try:
            await query.edit_message_text("Penghapusan riwayat dibatalkan.")
        except TelegramError:
            pass


async def handle_scraper_prompt(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Handle interactive text input when `scraper_prompt` is active in user_data."""
    state = context.user_data.get("scraper_prompt")
    if not state:
        return False

    message = _message_from(update)
    if time.time() - state.get("started", 0) > SCRAPER_PROMPT_TTL:
        context.user_data.pop("scraper_prompt", None)
        if message:
            await message.reply_text("⏱️ Sesi input scraper kedaluwarsa. Jalankan /riset atau /scrape lagi.")
        return True

    text = (message.text or "").strip() if message else ""
    if not text:
        if message:
            await message.reply_text("Kirim teks target atau URL yang valid, atau /batal untuk membatalkan.")
        return True

    context.user_data.pop("scraper_prompt", None)
    mode = state.get("mode")
    if mode == "direct" and is_web_url(text):
        await _run_direct_scrape_flow(update, context, text)
    elif mode == "direct":
        target, city = parse_place_query(
            text,
            default_city=context.application.bot_data.get("scraper_default_city", "Bandung"),
        )
        await _run_research_flow(update, context, f"{city} | {target}", place_search=True)
    else:
        await _run_research_flow(update, context, text)
    return True


async def cancel_scraper_prompt(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Cancel an active interactive scraper prompt if present."""
    if "scraper_prompt" not in context.user_data:
        return False
    context.user_data.pop("scraper_prompt", None)
    message = _message_from(update)
    if message:
        await message.reply_text("Sesi input scraper dibatalkan.")
    return True
