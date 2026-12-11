#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")/.." && pwd)"

# uv on Windows needs native paths, not Git Bash /c/... style
if command -v cygpath &>/dev/null; then
    SCRIPT_DIR="$(cygpath -w "$SCRIPT_DIR")"
fi

VENV_DIR="$SCRIPT_DIR/venv-stt-flow"

# ── 1. Platform detection and CLI arguments ────────────────────────────

detect_platform() {
    case "$(uname -s)" in
        Darwin)                echo "macos" ;;
        Linux)                 echo "linux" ;;
        MINGW*|MSYS*|CYGWIN*)  echo "windows" ;;
        *)                     echo "unknown" ;;
    esac
}

PLATFORM=""
AUTO_YES=false
EXTRA_SUFFIX=""

usage() {
    echo "Usage: $0 [options] [extras...]"
    echo ""
    echo "Options:"
    echo "  --platform OS   Override platform (macos, linux, windows)"
    echo "  --yes, -y       Accept detected platform without prompting"
    echo "  --help, -h      Show this help"
    echo ""
    echo "Optional extras:"
    echo "  pynput         Alternative hotkey support"
    echo "  clip_paste     Clipboard-based paste support"
    echo ""
    echo "Examples:"
    echo "  $0"
    echo "  $0 --yes"
    echo "  $0 --platform macos"
    echo "  $0 macos"
    echo "  $0 --yes pynput clip_paste"
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --platform)
            if [[ $# -lt 2 ]]; then
                echo "  [!!] missing value for --platform"
                exit 1
            fi
            PLATFORM="$2"
            shift 2
            ;;
        --yes|-y)
            AUTO_YES=true
            shift
            ;;
        --help|-h)
            usage
            exit 0
            ;;
        macos|linux|windows)
            # Preserve shorthand: ./scripts/setup.sh macos
            PLATFORM="$1"
            shift
            ;;
        pynput|clip_paste)
            EXTRA_SUFFIX="${EXTRA_SUFFIX},$1"
            shift
            ;;
        *)
            echo "  [!!] unknown argument: $1"
            usage
            exit 1
            ;;
    esac
done

# Validate explicit platform override
if [[ -n "$PLATFORM" ]]; then
    case "$PLATFORM" in
        macos|linux|windows) ;;
        *)
            echo "  [!!] invalid platform: $PLATFORM"
            exit 1
            ;;
    esac
else
    PLATFORM="$(detect_platform)"

    if [[ -t 0 && "$AUTO_YES" == false ]]; then
        echo ""
        echo "  Detected platform: $PLATFORM"

        if [[ "$PLATFORM" != "unknown" ]]; then
            while true; do
                read -r -p "  Is this correct? [Y/n]: " ANSWER
                case "$ANSWER" in
                    ""|y|Y|yes|YES) break ;;
                    n|N|no|NO)
                        PLATFORM="unknown"
                        break
                        ;;
                    *) echo "  Please enter yes or no." ;;
                esac
            done
        fi

        if [[ "$PLATFORM" == "unknown" ]]; then
            echo ""
            echo "  Select your platform:"
            echo "    1) macOS"
            echo "    2) Linux"
            echo "    3) Windows"
            echo ""

            while true; do
                read -r -p "  Platform [1-3]: " CHOICE
                case "$CHOICE" in
                    1) PLATFORM="macos"; break ;;
                    2) PLATFORM="linux"; break ;;
                    3) PLATFORM="windows"; break ;;
                    *) echo "  Please enter 1, 2, or 3." ;;
                esac
            done
        fi
    elif [[ "$PLATFORM" == "unknown" ]]; then
        echo "  [!!] unable to detect platform"
        echo "  Specify --platform macos|linux|windows"
        exit 1
    fi
fi

echo "  [ok] platform: $PLATFORM"

# Build project extras, e.g. [macos,pynput,clip_paste]
EXTRAS_STR="[${PLATFORM}${EXTRA_SUFFIX}]"
echo "  [ok] extras: ${PLATFORM}${EXTRA_SUFFIX//,/ }"

# ── 2. Find or install uv ──────────────────────────────────────────────

if command -v uv &>/dev/null; then
    UV="$(command -v uv)"
    echo "  [ok] uv found at $UV"
else
    echo "  [..] uv not found — installing via official script ..."

    if command -v curl &>/dev/null; then
        curl -LsSf https://astral.sh/uv/install.sh | sh
    elif command -v wget &>/dev/null; then
        wget -qO- https://astral.sh/uv/install.sh | sh
    else
        echo "  [!!] need curl or wget to install uv"
        exit 1
    fi

    # Make newly installed uv available in this shell
    if [[ -f "$HOME/.local/bin/env" ]]; then
        . "$HOME/.local/bin/env"
    fi
    if [[ -f "$HOME/.cargo/env" ]]; then
        . "$HOME/.cargo/env"
    fi

    export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"

    if command -v uv &>/dev/null; then
        UV="$(command -v uv)"
        echo "  [ok] uv installed at $UV"
    else
        echo "  [!!] uv installed but executable not found"
        echo "  Check ~/.local/bin and ~/.cargo/bin"
        exit 1
    fi
fi

# ── 3. Create virtual environment ──────────────────────────────────────

if [[ -f "$VENV_DIR/pyvenv.cfg" ]]; then
    echo "  [ok] virtual environment exists at $VENV_DIR"
else
    echo "  [..] creating virtual environment at $VENV_DIR ..."
    "$UV" venv "$VENV_DIR"
    echo "  [ok] virtual environment created"
fi

# Resolve platform-specific virtual environment paths
if [[ "$PLATFORM" == "windows" ]]; then
    VENV_PYTHON="$VENV_DIR/Scripts/python.exe"
    CLIENT_BIN="$VENV_DIR/Scripts/stt-flow.exe"
    ACTIVATE="$VENV_DIR/Scripts/activate"
else
    VENV_PYTHON="$VENV_DIR/bin/python"
    CLIENT_BIN="$VENV_DIR/bin/stt-flow"
    ACTIVATE="$VENV_DIR/bin/activate"
fi

if [[ ! -f "$VENV_PYTHON" ]]; then
    echo "  [!!] Python executable not found: $VENV_PYTHON"
    echo "  Check that the selected platform matches this environment."
    exit 1
fi

# ── 4. Install client + dependencies ───────────────────────────────────

echo "  [..] installing stt-flow client and dependencies ..."

if [[ -f "$SCRIPT_DIR/pyproject.toml" ]]; then
    "$UV" pip install \
        --python "$VENV_PYTHON" \
        -e "$SCRIPT_DIR${EXTRAS_STR}"
else
    echo "  [!!] pyproject.toml not found at $SCRIPT_DIR"
    echo "  Cannot install the project with platform extras."
    exit 1
fi

echo "  [ok] dependencies installed"

# ── 5. Print summary ───────────────────────────────────────────────────

echo ""
echo "  ─── Setup complete ───"
echo ""
echo "  Platform            : $PLATFORM"
echo "  Extras              : $EXTRAS_STR"
echo "  Virtual environment : $VENV_DIR"
echo "  Activate with       : source \"$ACTIVATE\""
echo "  Run the client      : \"$CLIENT_BIN\""
echo ""
echo "  Re-run with extras  : $0 pynput clip_paste"
echo "  Automatic install   : $0 --yes"
echo ""
echo "  Next steps:"
echo "    1. Run the client:"
echo "       ./run.sh"
echo ""
echo "       On first launch, you will be prompted interactively to select"
echo "       your microphone and set a hotkey."
echo ""
echo "       To change your microphone later:"
echo "         ./run.sh --microphone select
echo ""
echo "    2. (Optional) Start an STT transcription server — see"
echo "       the stt_servers/ folder for available servers."
echo "       Each server includes setup and run scripts, plus"
echo "       Docker and WSL instructions where applicable."
echo "       The server must run in a separate terminal window."
echo ""
echo "    3. Adjust settings: ./run.sh --help"
echo "       ./run.sh --set KEY VALUE or edit $SCRIPT_DIR/config.json"
echo ""
echo "  See README.md for more info."
