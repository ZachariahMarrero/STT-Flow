#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
VENV_DIR="$SCRIPT_DIR/.venv"

echo "==> ONNX Parakeet STT server — host setup (CPU)"
echo ""

# ── 1. Create virtual environment (via uv) ──────────────────────────

if [ -f "$VENV_DIR/pyvenv.cfg" ]; then
    echo "  [ok]  virtual environment exists at $VENV_DIR"
else
    echo "  [..]  creating virtual environment (Python 3.14) ..."
    uv venv --python 3.14 "$VENV_DIR"
    echo "  [ok]  virtual environment created"
fi

# uv venv places activate scripts in the same structure on all platforms
case "$(uname -s)" in
    MINGW*|MSYS*|CYGWIN*) ACTIVATE="$VENV_DIR/Scripts/activate" ;;
    *)                     ACTIVATE="$VENV_DIR/bin/activate" ;;
esac
source "$ACTIVATE"

# ── 2. Install dependencies ─────────────────────────────────────────

echo "  [..]  installing server dependencies ..."
uv pip install --quiet \
    onnxruntime \
    "onnx-asr[hub]" \
    fastapi \
    uvicorn \
    python-multipart

echo "  [ok]  dependencies installed"

# ── 3. Pre-download model ───────────────────────────────────────────

MODEL_DIR="$SCRIPT_DIR/model"
if ls "$MODEL_DIR"/*.onnx 2>/dev/null | head -1 >/dev/null; then
    echo "  [ok]  model already present at $MODEL_DIR"
else
    echo "  [..]  downloading model (int8 quantized, ~640 MB) ..."
    mkdir -p "$MODEL_DIR"
    uv pip install --quiet huggingface-hub
    hf download \
        istupakov/parakeet-tdt-0.6b-v3-onnx \
        --local-dir "$MODEL_DIR" \
        --include "*.int8.onnx" \
        --include "nemo128.onnx" \
        --include "vocab.txt" \
        --include "config.json"
    echo "  [ok]  model downloaded"
fi

# ── 4. Print summary ────────────────────────────────────────────────

echo ""
echo "  ─── Setup complete ───"
echo ""
echo "  Virtual environment : $VENV_DIR"
echo "  Activate with       : source \"$ACTIVATE\""
echo "  Run the server      : $SCRIPT_DIR/run.sh"
echo ""
echo "  Then send audio:"
echo '    curl -X POST -F "audio=@test.wav" http://127.0.0.1:8050/transcribe'
echo ""