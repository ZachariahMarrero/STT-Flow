#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

# Load .env if present (overrides env vars without cluttering shell)
if [ -f "$SCRIPT_DIR/.env" ]; then
    set -a
    source "$SCRIPT_DIR/.env"
    set +a
fi

VENV_DIR="$SCRIPT_DIR/.venv"
case "$(uname -s)" in
    MINGW*|MSYS*|CYGWIN*) ACTIVATE="$VENV_DIR/Scripts/activate" ;;
    *)                     ACTIVATE="$VENV_DIR/bin/activate" ;;
esac
if [ ! -f "$ACTIVATE" ]; then
    echo "  [!!]  virtual environment not found — run ./setup_host.sh first"
    exit 1
fi

source "$ACTIVATE"
cd "$SCRIPT_DIR/app"
exec uvicorn main:app --host 127.0.0.1 --port "${PORT:-8050}" "$@"
