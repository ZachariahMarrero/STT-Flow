#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
VENV_DIR="$SCRIPT_DIR/.venv"

echo "==> Parakeet server — host setup"
echo ""

# ── 1. Check for CUDA / GPU ────────────────────────────────────────

HAS_CUDA=0
if command -v nvidia-smi &>/dev/null; then
    echo "  [ok]  NVIDIA GPU detected"
    HAS_CUDA=1
else
    echo "  [..]  No NVIDIA GPU found — will use CPU (slower but works)"
    echo "        To use GPU, install NVIDIA drivers and CUDA toolkit."
    echo ""
fi

# ── 2. Create virtual environment ───────────────────────────────────

if [ -f "$VENV_DIR/pyvenv.cfg" ]; then
    echo "  [ok]  virtual environment exists at $VENV_DIR"
else
    echo "  [..]  creating virtual environment (Python 3.14) ..."
    uv venv --python 3.14 "$VENV_DIR"
    echo "  [ok]  virtual environment created"
fi
source "$VENV_DIR/bin/activate"

# ── 3. Install PyTorch ──────────────────────────────────────────────

if [ "$HAS_CUDA" -eq 1 ]; then
    echo "  [..]  installing PyTorch with CUDA support ..."
    # Default: auto-selects the latest CUDA build from PyPI.
    # If this fails, find the right index URL for your CUDA version at:
    #   https://pytorch.org/get-started/locally/
    # Then edit the line below to add:  --index-url <url>
    pip install --quiet torch
else
    echo "  [..]  installing PyTorch (CPU-only) ..."
    pip install --quiet torch --index-url https://download.pytorch.org/whl/cpu
fi

# ── 4. Install remaining dependencies ───────────────────────────────

echo "  [..]  installing server dependencies (this may take a while) ..."
pip install --quiet -r "$SCRIPT_DIR/requirements.txt"

echo "  [ok]  dependencies installed"

# ── 5. Check for ffmpeg ─────────────────────────────────────────────

if command -v ffmpeg &>/dev/null; then
    echo "  [ok]  ffmpeg found"
else
    echo "  [!!]  ffmpeg not found — install with:  sudo apt install ffmpeg"
fi

# ── 6. Print summary ────────────────────────────────────────────────

echo ""
echo "  ─── Setup complete ───"
echo ""
echo "  Virtual environment : $VENV_DIR"
echo "  Activate with       : source $VENV_DIR/bin/activate"
echo "  Run the server      : $SCRIPT_DIR/run.sh"
echo "  Config via .env     : $SCRIPT_DIR/.env"
echo "                        (see docker-compose.yml for available vars)"
echo ""
echo "  The model (~2.5 GB) downloads on first run."
echo "  Model cache location : ~/.cache/huggingface/hub/"
echo ""
echo "  To run without GPU (CPU-only):"
echo "    export CUDA_VISIBLE_DEVICES=-1"
echo ""
