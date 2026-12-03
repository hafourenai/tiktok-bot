#!/data/data/com.termux/files/usr/bin/bash
set -Eeuo pipefail

# Update source and runtime dependencies for Honey Assistant on Termux.
# Run this script from the repository or invoke it by its path.

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RESET='\033[0m'

info() { printf '%b[INFO]%b %s\n' "$GREEN" "$RESET" "$*"; }
warn() { printf '%b[WARN]%b %s\n' "$YELLOW" "$RESET" "$*" >&2; }
fatal() { printf '%b[ERROR]%b %s\n' "$RED" "$RESET" "$*" >&2; exit 1; }

command -v git >/dev/null 2>&1 || fatal "Git belum terpasang. Jalankan: pkg install git"

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || fatal "Skrip harus berada di dalam clone repository Git."
cd "$ROOT"

command -v python >/dev/null 2>&1 || fatal "Python belum terpasang. Jalankan: pkg install python"

# Never overwrite local tracked edits or pull into a conflicted worktree.
if ! git diff --quiet || ! git diff --cached --quiet; then
    fatal "Ada perubahan tracked lokal. Commit/stash perubahan tersebut sebelum menjalankan updater."
fi
if [ -n "$(git ls-files --others --exclude-standard)" ]; then
    warn "Ada file lokal untracked; file tersebut tidak akan dihapus oleh updater."
fi

BRANCH="$(git branch --show-current)"
[ -n "$BRANCH" ] || fatal "HEAD sedang detached; checkout branch terlebih dahulu."

info "Mengambil pembaruan branch $BRANCH dari remote..."
git pull --ff-only

# Termux may need compilation tools for Python packages with native extensions.
if command -v pkg >/dev/null 2>&1; then
    if ! command -v clang >/dev/null 2>&1; then
        warn "clang belum terpasang; beberapa dependency Python mungkin perlu compiler. Pasang dengan: pkg install clang"
    fi
fi

VENV_DIR="$ROOT/.venv"
if [ ! -x "$VENV_DIR/bin/python" ]; then
    info "Membuat virtual environment Python..."
    python -m venv "$VENV_DIR" || fatal "Gagal membuat virtual environment. Pastikan Python Termux terpasang dengan benar."
fi

# shellcheck disable=SC1091
. "$VENV_DIR/bin/activate"
info "Memperbarui dependency Python..."
if [[ "${PREFIX:-}" == /data/data/com.termux/* ]] || [[ "${TERMUX_VERSION:-}" != "" ]]; then
    # Keep Termux's package-managed pip; replacing it via pip can break installation.
    info "Termux terdeteksi: pip tidak diperbarui melalui pip. Gunakan pkg upgrade python-pip bila diperlukan."
else
    python -m pip install --upgrade pip
fi
python -m pip install -r "$ROOT/requirements.txt"

if [ -f "$ROOT/package-lock.json" ] && [ -f "$ROOT/package.json" ]; then
    command -v npm >/dev/null 2>&1 || fatal "npm belum tersedia. Jalankan: pkg install nodejs-lts"
    info "Memperbarui dependency Node.js..."
    npm ci --prefix "$ROOT"
fi

info "Pembaruan selesai. Konfigurasi .env tidak diubah."
printf 'Jalankan bot dengan: cd %q && source .venv/bin/activate && python bot.py\n' "$ROOT"
