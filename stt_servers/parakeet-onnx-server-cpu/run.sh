#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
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
exec uvicorn app.main:app --host "${HOST:-127.0.0.1}" --port "${PORT:-8050}" "$@"