#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")/.." && pwd)"

# Resolve all paths relative to the project root so the script works
# from any working directory.
cd "$SCRIPT_DIR"

# ── Platform detection ──────────────────────────────────────────────

detect_platform() {
    case "$(uname -s)" in
        Darwin)                echo "macos" ;;
        Linux)                 echo "linux" ;;
        MINGW*|MSYS*|CYGWIN*)  echo "windows" ;;
        *)                     echo "unknown" ;;
    esac
}

# Detect the *host* platform (the machine running the script).
HOST_PLATFORM="$(detect_platform)"

PLATFORM=""
C_SPEEDUPS_ONLY=false
CACHE_BUILD_DATA=false
FULL_BUILD=false
NUITKA_WE_INSTALLED=false
MSVC_WE_INSTALLED=false
MINGW_WE_INSTALLED=false

usage() {
    echo "Usage: $0 [options]"
    echo ""
    echo "Options:"
    echo "  --platform OS        Target platform (macos, linux, windows)"
    echo "  --c-speedups-only    Build C speedups only, skip Nuitka compilation"
    echo "  --cache-build-data   Keep intermediate build artifacts (speedups, dist/)"
    echo "  --full               Include all optional deps (pynput, pyautogui, pyperclip)"
    echo "  --help, -h           Show this help"
    echo ""
    echo "Examples:"
    echo "  $0                          Full build (speedups + Nuitka)"
    echo "  $0 --cache-build-data       Full build, keep intermediates"
    echo "  $0 --c-speedups-only        C speedups only, run with: uv run stt-flow"
    echo "  $0 --platform macos         Cross-target (with warning)"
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
        --c-speedups-only)
            C_SPEEDUPS_ONLY=true
            shift
            ;;
        --cache-build-data)
            CACHE_BUILD_DATA=true
            shift
            ;;
        --full)
            FULL_BUILD=true
            shift
            ;;
        --help|-h)
            usage
            exit 0
            ;;
        *)
            echo "  [!!] unknown argument: $1"
            usage
            exit 1
            ;;
    esac
done

if [[ -z "$PLATFORM" ]]; then
    PLATFORM="$HOST_PLATFORM"
fi

case "$PLATFORM" in
    macos|linux|windows) ;;
    *)
        echo "  [!!] invalid platform: $PLATFORM (expected macos, linux, windows)"
        exit 1
        ;;
esac

if [[ "$PLATFORM" != "$HOST_PLATFORM" ]]; then
    echo "  [!]  ── Platform override notice ────────────────────────────────────"
    echo "  [!]"
    echo "  [!]  You set --platform=$PLATFORM but the build tools on this machine"
    echo "  [!]  are for $HOST_PLATFORM.  This flag only controls output naming"
    echo "  [!]  and some flags — it does NOT enable cross-compilation."
    echo "  [!]"
    echo "  [!]  The compiled binary will be built for $HOST_PLATFORM regardless"
    echo "  [!]  of what --platform is set to.  Use this only to correct a"
    echo "  [!]  failed automatic detection."
    echo "  [!]"
    echo "  [!]  ────────────────────────────────────────────────────────────────"
    echo ""
    if [[ -t 0 ]]; then
        while true; do
            read -r -p "  Continue with this override? [y/N]: " ANSWER
            case "$ANSWER" in
                y|Y|yes|YES)
                    echo "  [ok]  continuing with override"
                    break
                    ;;
                ""|n|N|no|NO)
                    echo "  [..]  exiting — remove --platform or set it to $HOST_PLATFORM"
                    exit 0
                    ;;
                *) echo "  Please enter yes or no." ;;
            esac
        done
    fi
fi

echo "  [ok] platform: $PLATFORM"

# ── Platform-specific settings ──────────────────────────────────────

case "$PLATFORM" in
    windows)
        OUTPUT_FILENAME="stt-flow.exe"
        SPEEDUP_GLOB="stt_flow/_speedups*.dll"
        NUITKA_MODE="--onefile"
        ;;
    macos)
        OUTPUT_FILENAME="stt-flow"
        SPEEDUP_GLOB="stt_flow/_speedups*.dylib"
        NUITKA_MODE="--mode=app"
        ;;
    linux)
        OUTPUT_FILENAME="stt-flow"
        SPEEDUP_GLOB="stt_flow/_speedups*.so"
        NUITKA_MODE="--onefile"
        ;;
esac

# ── Locate Python ───────────────────────────────────────────────────

PYTHON=""
PYTHON_WE_INSTALLED=false

# Prefer the project virtual environment created by scripts/setup.sh.
case "$HOST_PLATFORM" in
    windows) VENV_PYTHON="$SCRIPT_DIR/venv-stt-flow/Scripts/python.exe" ;;
    *)       VENV_PYTHON="$SCRIPT_DIR/venv-stt-flow/bin/python" ;;
esac

if [[ -x "$VENV_PYTHON" ]]; then
    PYTHON="$VENV_PYTHON"
    echo "  [ok] using venv: $PYTHON"
else
    PYTHON="python"
    echo "  [..] using default python (no venv found at $VENV_PYTHON)"
fi

# On macOS, check whether the Python is a bulky standalone build
# (python-build-standalone with MODULE_BUILDTYPE=static). If so, try to
# use a dynamically-linked Python so the final Nuitka binary is leaner
# (~10–15 MB instead of ~50 MB).  We try Homebrew first, then Micromamba.
BUILD_PROVIDER=""  # "homebrew" or "micromamba" once selected

if [[ "$HOST_PLATFORM" == "macos" && "$C_SPEEDUPS_ONLY" == false ]]; then
    BUILD_TYPE="$("$PYTHON" -c "import sysconfig; print(sysconfig.get_config_var('MODULE_BUILDTYPE') or '')" 2>/dev/null || true)"

    if [[ "$BUILD_TYPE" == "static" ]]; then
        # ── Option A: Homebrew ──────────────────────────────────────
        HOMEBREW_PYTHON=""
        # Probe both Apple Silicon and Intel Homebrew paths
        for HB_PREFIX in /opt/homebrew /usr/local; do
            for VER in 3.12 3.13 3.14; do
                HB_CANDIDATE="$HB_PREFIX/bin/python$VER"
                if [[ -x "$HB_CANDIDATE" ]]; then
                    HB_BUILD="$("$HB_CANDIDATE" -c "import sysconfig; print(sysconfig.get_config_var('MODULE_BUILDTYPE') or '')" 2>/dev/null || true)"
                    if [[ "$HB_BUILD" != "static" ]]; then
                        HOMEBREW_PYTHON="$HB_CANDIDATE"
                        BUILD_PROVIDER="homebrew"
                        break 2
                    fi
                fi
            done
        done

        # If a usable Homebrew Python was found, point PYTHON at it
        if [[ -n "$HOMEBREW_PYTHON" ]]; then
            PYTHON="$HOMEBREW_PYTHON"
            echo "  [ok]  using Homebrew Python: $PYTHON"
        fi

        # If Homebrew is installed but we don't have a suitable Python yet, offer to install
        if [[ -z "$BUILD_PROVIDER" ]] && command -v brew &>/dev/null && [[ -t 0 ]]; then
            echo ""
            echo "  ── Leaner macOS build ────────────────────────────────────────"
            echo "  Your Python is a standalone build (python-build-standalone)"
            echo "  which produces a ~50 MB Nuitka binary.  Using Homebrew's Python"
            echo "  instead gives a ~10–15 MB binary."
            echo ""
            echo "  Homebrew is installed.  We can install Python via Homebrew,"
            echo "  create a fresh venv with it, and re-install dependencies."
            echo "  Size: ~30 MB     Time: a minute or two."
            echo ""
            echo "  ── Manual install ───────────────────────────────────────────"
            echo "  brew install python@3.12"
            echo "  uv venv --python \$(brew --prefix)/bin/python3.12 --no-managed-python"
            echo "  uv pip install -e '.[macos]' nuitka[onefile]"
            echo "  Then re-run this script."
            echo ""
            while true; do
                read -r -p "  Install Homebrew Python? [y/N]: " ANSWER
                case "$ANSWER" in
                    y|Y|yes|YES)
                        echo "  [..]  installing python@3.12 via Homebrew ..."
                        brew install python@3.12
                        HOMEBREW_PREFIX="$(brew --prefix)"
                        PYTHON="$HOMEBREW_PREFIX/bin/python3.12"
                        BUILD_PROVIDER="homebrew"
                        PYTHON_WE_INSTALLED=true
                        echo "  [ok]  Homebrew Python: $PYTHON"
                        break
                        ;;
                    ""|n|N|no|NO)
                        echo "  [..]  keeping standalone Python (binary will be ~50 MB)"
                        break
                        ;;
                    *) echo "  Please enter yes or no." ;;
                esac
            done
        fi

        # ── Option B: Micromamba (no Homebrew) ──────────────────────

        if [[ -z "$BUILD_PROVIDER" ]]; then
            BUILD_DIR="$SCRIPT_DIR/.build"

            # Check if a cached Micromamba Python already exists
            if [[ -x "$BUILD_DIR/python/bin/python" ]]; then
                if "$BUILD_DIR/python/bin/python" -c \
                    "import sys; assert sys.version_info[:2] == (3, 14)" \
                    2>/dev/null; then
                    BUILD_PROVIDER="micromamba"
                    echo "  [ok]  reusing cached private Python"
                fi
            fi
        fi

        if [[ -z "$BUILD_PROVIDER" ]] && [[ -t 0 ]]; then
            BUILD_DIR="$SCRIPT_DIR/.build"
            MAMBA_BIN="$BUILD_DIR/tools/bin/micromamba"

            echo ""
            echo "  ── Leaner macOS build (Micromamba) ────────────────────────────"
            echo "  Your Python is a standalone build (python-build-standalone)"
            echo "  which produces a ~50 MB Nuitka binary.  We can provision a"
            echo "  private Python via Micromamba (no admin needed) for a ~10–15"
            echo "  MB binary instead."
            echo ""
            echo "  Size: ~70 MB download / ~120 MB on disk"
            echo "  Time: a minute or two."
            echo "  All files live in .build/ and can be removed afterward."
            echo ""
            while true; do
                read -r -p "  Download Micromamba and build a private Python? [y/N]: " ANSWER
                case "$ANSWER" in
                    y|Y|yes|YES)
                        echo "  [..]  downloading Micromamba ..."
                        mkdir -p "$BUILD_DIR/tools"
                        case "$(uname -m)" in
                            arm64)  MAMBA_URL="https://micro.mamba.pm/api/micromamba/osx-arm64/latest" ;;
                            x86_64) MAMBA_URL="https://micro.mamba.pm/api/micromamba/osx-64/latest" ;;
                            *)
                                echo "  [!!]  unsupported architecture: $(uname -m)"
                                break
                                ;;
                        esac
                        if command -v curl &>/dev/null; then
                            curl -# -Lo "$BUILD_DIR/micromamba.tar.bz2" "$MAMBA_URL"
                        elif command -v wget &>/dev/null; then
                            wget -q --show-progress -O "$BUILD_DIR/micromamba.tar.bz2" "$MAMBA_URL"
                        else
                            echo "  [!!]  need curl or wget"
                            break
                        fi
                        tar -xjf "$BUILD_DIR/micromamba.tar.bz2" -C "$BUILD_DIR/tools" bin/micromamba 2>&1
                        rm -f "$BUILD_DIR/micromamba.tar.bz2"

                        if [[ ! -x "$MAMBA_BIN" ]]; then
                            echo "  [!!]  failed to extract Micromamba — check .build/tools/"
                            break
                        fi
                        echo "  [ok]  Micromamba downloaded"

                        echo "  [..]  creating private Python 3.14 environment ..."
                        export MAMBA_ROOT_PREFIX="$BUILD_DIR/mamba"
                        if "$MAMBA_BIN" create -y -p "$BUILD_DIR/python" -c conda-forge python=3.14; then
                            BUILD_PROVIDER="micromamba"
                            echo "  [ok]  private Python ready: $BUILD_DIR/python/bin/python"
                        else
                            echo "  [!!]  Micromamba failed to create the Python environment."
                            echo "        Check the error above or install Python manually."
                        fi
                        break
                        ;;
                    ""|n|N|no|NO)
                        echo "  [..]  keeping standalone Python (binary will be ~50 MB)"
                        break
                        ;;
                    *) echo "  Please enter yes or no." ;;
                esac
            done
        fi

        # ── Build venv for whichever provider was chosen ────────────

        if [[ "$BUILD_PROVIDER" == "homebrew" ]]; then
            BUILD_VENV="$SCRIPT_DIR/.build/venv"
            echo "  [..]  creating build venv at $BUILD_VENV ..."
            mkdir -p "$(dirname "$BUILD_VENV")"
            rm -rf "$BUILD_VENV"
            uv venv --python "$PYTHON" "$BUILD_VENV"
            PYTHON="$BUILD_VENV/bin/python"
            echo "  [..]  installing dependencies into build venv ..."
            uv pip install --python "$PYTHON" -e "$SCRIPT_DIR[macos]" nuitka[onefile]
            echo "  [ok]  build venv ready with Homebrew Python"

        elif [[ "$BUILD_PROVIDER" == "micromamba" ]]; then
            BUILD_VENV="$BUILD_DIR/venv"
            echo "  [..]  creating build venv at $BUILD_VENV ..."
            rm -rf "$BUILD_VENV"
            uv venv --python "$BUILD_DIR/python/bin/python" "$BUILD_VENV"
            PYTHON="$BUILD_VENV/bin/python"
            echo "  [..]  installing dependencies into build venv ..."
            uv pip install --python "$PYTHON" -e "$SCRIPT_DIR[macos]" nuitka[onefile]
            echo "  [ok]  build venv ready with Micromamba Python"
            PYTHON_WE_INSTALLED=true
        fi
    fi
fi

# ── C compiler detection (Windows interactive) ──────────────────────

# Remove stale speedup files from other platforms — Nuitka would
# otherwise try to link them as native extensions and fail.
rm -f stt_flow/_speedups_*.so stt_flow/_speedups_*.dll stt_flow/_speedups_*.dylib

CC=""
NUITKA_MINGW=false

if [[ "$HOST_PLATFORM" == "windows" ]]; then
    # Speedups use GCC (MinGW).  Nuitka auto-detects MSVC on its own.
    # Detect MSVC presence for guidance only (not used for speedups).
    VSWHERE="/c/Program Files (x86)/Microsoft Visual Studio/Installer/vswhere.exe"
    MSVC_PRESENT=false
    if [[ -x "$VSWHERE" ]]; then
        CL_PATH="$("$VSWHERE" -latest -products '*' \
            -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 \
            -find "VC/Tools/MSVC/**/bin/Hostx64/x64/cl.exe" \
            2>/dev/null | tr -d '\r' | head -1)"
        if [[ -x "$CL_PATH" ]]; then
            MSVC_PRESENT=true
            echo "  [ok]  MSVC detected (Nuitka will use it)"
        fi
    fi

    # ── MSVC not found? Offer to install (for Nuitka) ──────────────
    if [[ "$MSVC_PRESENT" == false ]] && [[ -t 0 ]]; then
        echo ""
        echo "  ── What is MSVC? ────────────────────────────────────────────"
        echo "  MSVC (Microsoft Visual C++) is the native C compiler for"
        echo "  Windows.  Nuitka uses it under the hood to turn Python code"
        echo "  into a native .exe — it's the most reliable option on Windows."
        echo ""
        echo "  We can download and install the Build Tools for you."
        echo "  Size: ~1-2 GB     Time: a few minutes (depends on connection)."
        echo "  After the build finishes we can also uninstall it, so it"
        echo "  doesn't stay on your system unless you want to keep it."
        echo ""
        echo "  ── Manual install ───────────────────────────────────────────"
        echo "  1. Download the installer:"
        echo "     https://visualstudio.microsoft.com/downloads/#build-tools-for-visual-studio"
        echo "  2. Run it and select the \"Desktop development with C++\" workload."
        echo "  3. Open a new terminal and re-run this script."
        echo ""
        echo "  ── Alternative ──────────────────────────────────────────────"
        echo "  If you prefer not to install MSVC, we can use MinGW (GCC)"
        echo "  instead.  GCC will work for the C speedups, but Nuitka with"
        echo "  GCC is less tested and can have issues with dependency"
        echo "  scanning.  MSVC is the recommended path."
        echo ""
        while true; do
            read -r -p "  Install MSVC Build Tools? (y=install / n=skip) [y/N]: " ANSWER
            case "$ANSWER" in
                y|Y|yes|YES)
                    echo "  [..]  downloading Visual Studio Build Tools (~1-2 GB) ..."
                    VS_INSTALLER="$SCRIPT_DIR/vs_BuildTools.exe"
                    if command -v curl &>/dev/null; then
                        curl -# -Lo "$VS_INSTALLER" "https://aka.ms/vs/17/release/vs_BuildTools.exe"
                    elif command -v wget &>/dev/null; then
                        wget -q --show-progress -O "$VS_INSTALLER" "https://aka.ms/vs/17/release/vs_BuildTools.exe"
                    else
                        echo "  [!!]  need curl or wget"
                        break
                    fi
                    echo "  [..]  installing (this may take several minutes) ..."
                    if "$VS_INSTALLER" --quiet --wait \
                        --add Microsoft.VisualStudio.Workload.VCTools \
                        --includeRecommended; then
                        echo "  [ok]  MSVC installed."
                        MSVC_WE_INSTALLED=true
                    else
                        echo "  [!!]  MSVC installation failed."
                        echo "        Install manually from:"
                        echo "        https://visualstudio.microsoft.com/downloads/#build-tools-for-visual-studio"
                    fi
                    rm -f "$VS_INSTALLER"
                    break
                    ;;
                ""|n|N|no|NO)
                    echo "  [..]  skipping MSVC (Nuitka will work without it)"
                    break
                    ;;
                *) echo "  Please enter yes or no." ;;
            esac
        done
    fi

    # GCC is used for C speedups. MSVC, when available, is preferred for Nuitka.
    MSYS2_ROOT="C:/msys64"
    MSYS2_GCC="$MSYS2_ROOT/ucrt64/bin/gcc.exe"
    MSYS2_BASH="$MSYS2_ROOT/usr/bin/bash.exe"

    # 1. Reuse an existing compiler.
    if command -v gcc >/dev/null 2>&1; then
        CC="$(command -v gcc)"
    elif [[ -x "$MSYS2_GCC" ]]; then
        CC="$MSYS2_GCC"
    fi

    # 2. If missing, explain the options and ask before installing anything.
    if [[ -z "$CC" ]]; then
        echo ""
        echo "  [..]  GCC (MinGW/UCRT64) was not found."
        echo "        The C speedups require GCC; no compilation has been skipped yet."
        echo ""
        echo "  ── What is MinGW/GCC? ──────────────────────────────────────"
        echo "  GCC is the GNU C compiler.  MSYS2 provides a UCRT64 build of GCC"
        echo "  that can compile the native C speedups on Windows."
        echo ""
        echo "  MSVC (Microsoft Visual C++) is preferred for Nuitka, but it does"
        echo "  not replace GCC for the speedups in this build script."
        echo "  If MSVC is unavailable, Nuitka can also try MinGW GCC."
        echo ""
        echo "  ── Automatic install ───────────────────────────────────────"
        if [[ -x "$MSYS2_BASH" ]]; then
            echo "  MSYS2 is already installed.  We can install its UCRT64 GCC"
            echo "  package using pacman without reinstalling MSYS2."
        else
            echo "  We can install MSYS2 using winget, then install its UCRT64 GCC"
            echo "  package using pacman.  Download and disk sizes vary."
        fi
        echo "  This script will configure PATH temporarily for the build."
        echo ""
        echo "  ── Manual install ──────────────────────────────────────────"
        echo "  1. Install MSYS2 if needed: https://www.msys2.org/"
        echo "  2. Open the MSYS2 UCRT64 terminal and run:"
        echo '     pacman -S --needed mingw-w64-ucrt-x86_64-gcc'
        echo "  3. Re-run this script.  It checks $MSYS2_GCC even if"
        echo "     the UCRT64 bin directory is not on your PATH."
        echo ""

        if [[ ! -t 0 ]]; then
            echo "  [!!]  No GCC found, and this build is noninteractive."
            echo "        Install GCC manually as described above, then re-run."
            exit 1
        fi

        while true; do
            read -r -p "  Install MinGW/GCC through MSYS2? [y/N]: " ANSWER
            case "$ANSWER" in
                y|Y|yes|YES) break ;;
                ""|n|N|no|NO)
                    echo ""
                    echo "  [..]  GCC installation declined; build canceled."
                    echo "        The C speedups require GCC, including when using"
                    echo "        --c-speedups-only."
                    echo "        MSVC is recommended for Nuitka, but does not replace"
                    echo "        this script's GCC requirement for the speedups."
                    echo ""
                    echo "  Required for speedups: MSYS2/GCC: https://www.msys2.org/"
                    echo '            pacman -S mingw-w64-ucrt-x86_64-gcc'
                    echo "  Separately, for Nuitka: MSVC Build Tools (recommended):"
                    echo "            https://visualstudio.microsoft.com/downloads/#build-tools-for-visual-studio"
                    exit 1
                    ;;
                *) echo "  Please enter yes or no." ;;
            esac
        done

        # 3. Provision MSYS2 only if the default installation is absent.
        if [[ ! -x "$MSYS2_BASH" ]]; then
            if ! command -v winget.exe >/dev/null 2>&1; then
                echo "  [!!] MSYS2 is missing, and winget is unavailable."
                echo "       Install MSYS2 from https://www.msys2.org/ and re-run."
                exit 1
            fi
            echo "  [..] Installing MSYS2 via winget ..."
            if ! winget.exe install --id MSYS2.MSYS2 --exact --silent \
                 --accept-source-agreements --accept-package-agreements; then
                echo "  [!!] MSYS2 installation failed."
                exit 1
            fi
            MINGW_WE_INSTALLED=true
        fi

        if [[ ! -x "$MSYS2_BASH" ]]; then
            echo "  [!!] Cannot find MSYS2 Bash at $MSYS2_BASH"
            echo "       If installed elsewhere, update MSYS2_ROOT above."
            exit 1
        fi

        # 4. Install the native UCRT64 GCC package inside MSYS2's environment.
        echo "  [..] Installing GCC through MSYS2 pacman ..."
        if ! MSYSTEM=UCRT64 "$MSYS2_BASH" -lc \
             'pacman -S --needed --noconfirm mingw-w64-ucrt-x86_64-gcc'; then
            echo "  [!!] GCC installation failed. Try updating MSYS2 with pacman -Syu."
            exit 1
        fi

        if [[ ! -x "$MSYS2_GCC" ]]; then
            echo "  [!!] GCC was not found after installation at $MSYS2_GCC"
            exit 1
        fi
        CC="$MSYS2_GCC"
    fi

    # Ensure Nuitka can locate MSYS2 GCC if it was found outside PATH.
    if [[ "$CC" == "$MSYS2_GCC" ]]; then
        export PATH="/c/msys64/ucrt64/bin:$PATH"
    fi

    if ! "$CC" --version >/dev/null 2>&1; then
        echo "  [!!] Found GCC ($CC), but it cannot execute."
        exit 1
    fi
    echo "  [ok] C compiler for speedups: $CC"

    # Select MinGW for Nuitka only when MSVC is not present/just installed.
    if [[ "$MSVC_PRESENT" == false && "$MSVC_WE_INSTALLED" == false ]]; then
        NUITKA_MINGW=true
    fi
else
    # macOS / Linux: check for gcc or clang
    if command -v gcc &>/dev/null; then
        CC="gcc"
    elif command -v clang &>/dev/null; then
        CC="clang"
    fi

    if [[ -z "$CC" ]]; then
        echo "  [!!]  no C compiler found (gcc/clang)"
        echo "        Install gcc or clang and re-run."
        echo "        Without a compiler, C speedups won't build and Nuitka may also fail."
        echo ""
        if [[ -t 0 ]]; then
            while true; do
                read -r -p "  Continue anyway? [y/N]: " ANSWER
                case "$ANSWER" in
                    y|Y|yes|YES)
                        echo "  [..]  continuing without C compiler"
                        break
                        ;;
                    ""|n|N|no|NO)
                        echo "  [..]  exiting — install gcc/clang and re-run"
                        exit 0
                        ;;
                    *) echo "  Please enter yes or no." ;;
                esac
            done
        fi
        if [[ "$C_SPEEDUPS_ONLY" == true ]]; then
            exit 1
        fi
        echo "  [..]  skipping C speedups (pure Python fallback will be used)"
    fi
fi

# ── Build C speedups ────────────────────────────────────────────────

if [[ -n "$CC" ]]; then
    echo "  [ok]  C compiler: $CC"
    echo "==> Building C speedups_fast ..."
    "$PYTHON" tools/build_speedups.py safe --cc "$CC"
    "$PYTHON" tools/build_speedups.py native --cc "$CC"
fi

# ── Compile with Nuitka (skipped with --c-speedups-only) ─────────────────────

if [[ "$C_SPEEDUPS_ONLY" == true ]]; then
    echo ""
    echo "  ─── C speedups built ───"
    echo ""
    echo "  Run the client with:  uv run stt-flow"
    echo "  Or full compile with: $0"
    echo ""
else
    echo "==> Compiling stt-flow ..."

    # ── Full build: install extra optional deps ──────────────────────
    _EXTRAS_WE_INSTALLED=false
    if [[ "$FULL_BUILD" == true ]]; then
        _EXTRAS="pynput pyautogui pyperclip"
        _MISSING=()
        for _pkg in $_EXTRAS; do
            if ! "$PYTHON" -c "import $_pkg" 2>/dev/null; then
                _MISSING+=("$_pkg")
            fi
        done
        if [[ ${#_MISSING[@]} -gt 0 ]]; then
            echo "  [..]  installing extra deps for full build: ${_MISSING[*]} ..."
            uv pip install --python "$PYTHON" --quiet "${_MISSING[@]}"
            _EXTRAS_WE_INSTALLED=true
            echo "  [ok]  extra deps installed"
        else
            echo "  [ok]  all extra deps already present"
        fi
    fi

    # Install Nuitka if not already present
    if ! "$PYTHON" -m nuitka --version &>/dev/null; then
        echo "  [..]  installing nuitka[onefile] ..."
        uv pip install --python "$PYTHON" --quiet "nuitka[onefile]"
        NUITKA_WE_INSTALLED=true
        echo "  [ok]  nuitka[onefile] installed"
    else
        echo "  [ok]  nuitka found"
    fi

    NUITKA_ARGS=(
        "$NUITKA_MODE"
        --output-dir="$SCRIPT_DIR/dist"
        --lto=yes
        --python-flag="-O"
        --python-flag=no_docstrings
        --include-package=stt_flow
    )

    # Nuitka 4.3.5+ detects .so files as native extensions on Linux and
    # refuses to also include them as data files. Skip for Linux only.
    if [[ "$PLATFORM" != "linux" ]]; then
        NUITKA_ARGS+=(--include-data-files="$SPEEDUP_GLOB=stt_flow/")
    fi

    # Exclude platform-irrelevant DLLs that Nuitka's scanner picks up
    # from cross-platform packages like sounddevice.
    if [[ "$PLATFORM" != "windows" ]]; then
        NUITKA_ARGS+=(--noinclude-dlls="*.dll")
    fi

    if [[ "$PLATFORM" == "windows" ]]; then
        NUITKA_ARGS+=(
            --experimental=force-dependencies-pefile
            --include-windows-runtime-dlls=no
        )
        if [[ "$NUITKA_MINGW" == true ]]; then
            # MinGW64 --mingw64 doesn't support Python 3.13+ without a
            # workaround flag. Check the Python version and adapt.
            PY_MAJOR="$("$PYTHON" -c "import sys; print(sys.version_info.major)" 2>/dev/null || echo 0)"
            PY_MINOR="$("$PYTHON" -c "import sys; print(sys.version_info.minor)" 2>/dev/null || echo 0)"
            if (( PY_MAJOR > 3 || (PY_MAJOR == 3 && PY_MINOR >= 13) )); then
                NUITKA_ARGS+=(--experimental=force-mingw64)
            else
                NUITKA_ARGS+=(--mingw64)
            fi
        fi
    fi

    if [[ "$CACHE_BUILD_DATA" == false ]]; then
        NUITKA_ARGS+=(--remove-output)
    fi

    if [[ "$NUITKA_MODE" == "--onefile" ]]; then
        NUITKA_ARGS+=(
            --onefile-cache-mode=cached
            --onefile-tempdir-spec='{CACHE_DIR}/stt-flow'
        )
    fi

    if [[ "$PLATFORM" == "macos" ]]; then
        ICON="$SCRIPT_DIR/icons/stt-flow.icns"
        if [[ -f "$ICON" ]]; then
            NUITKA_ARGS+=(--macos-app-icon="$ICON")
        fi
    fi

    if [[ "$PLATFORM" == "windows" ]]; then
        ICON="$SCRIPT_DIR/icons/stt-flow.png"
        if [[ -f "$ICON" ]]; then
            NUITKA_ARGS+=(--windows-icon-from-ico="$ICON")
        fi
    fi

    NUITKA_ARGS+=(
        --product-version=1.0
        --output-filename="$OUTPUT_FILENAME"
        "stt_flow/run.py"
    )

    "$PYTHON" -m nuitka "${NUITKA_ARGS[@]}"

    if [[ "$CACHE_BUILD_DATA" == false ]]; then
        if [[ "$PLATFORM" == "macos" ]]; then
            # Find the .app bundle Nuitka created (named after the module)
            APP_BUNDLE="$(ls -d "$SCRIPT_DIR/dist"/*.app 2>/dev/null | head -1)"
            if [[ -z "$APP_BUNDLE" ]]; then
                echo "  [!!]  no .app bundle found in dist/"
                exit 1
            fi
            mv "$APP_BUNDLE" "$SCRIPT_DIR/dist/$OUTPUT_FILENAME.app" 2>/dev/null || true
            mv "$SCRIPT_DIR/dist/$OUTPUT_FILENAME.app" "$SCRIPT_DIR/"
            rm -rf "$SCRIPT_DIR/dist"
            BINARY="$SCRIPT_DIR/$OUTPUT_FILENAME.app"
        else
            mv "$SCRIPT_DIR/dist/$OUTPUT_FILENAME" "$SCRIPT_DIR/"
            rm -rf "$SCRIPT_DIR/dist"
            BINARY="$SCRIPT_DIR/$OUTPUT_FILENAME"
        fi
    else
        if [[ "$PLATFORM" == "macos" ]]; then
            APP_BUNDLE="$(ls -d "$SCRIPT_DIR/dist"/*.app 2>/dev/null | head -1)"
            if [[ -z "$APP_BUNDLE" ]]; then
                echo "  [!!]  no .app bundle found in dist/"
                exit 1
            fi
            mv "$APP_BUNDLE" "$SCRIPT_DIR/dist/$OUTPUT_FILENAME.app" 2>/dev/null || true
            BINARY="$SCRIPT_DIR/dist/$OUTPUT_FILENAME.app"
        else
            BINARY="$SCRIPT_DIR/dist/$OUTPUT_FILENAME"
        fi
    fi

    echo ""
    echo "  ─── Build complete ───"
    echo ""
    echo "  Binary: $BINARY"
    echo ""

    # ── macOS: wrap binary in a terminal-launcher script ─────────────

    if [[ "$PLATFORM" == "macos" ]]; then
        APP_BUNDLE="$BINARY"
        BINARY_NAME="$OUTPUT_FILENAME"
        MACOS_DIR="$APP_BUNDLE/Contents/MacOS"

        # Rename the real binary so the launcher can call it
        mv "$MACOS_DIR/$BINARY_NAME" "$MACOS_DIR/${BINARY_NAME}-bin"

        # Create a shell launcher that opens Terminal and runs the binary
        cat > "$MACOS_DIR/$BINARY_NAME" << 'LAUNCHER_EOF'
#!/bin/bash
BIN="$(cd "$(dirname "$0")" && pwd)/stt-flow-bin"
open -a Terminal "$BIN"
LAUNCHER_EOF
        chmod +x "$MACOS_DIR/$BINARY_NAME"
    fi

    # ── Clean up Nuitka if we installed it (before removing Python!) ──

    if [[ "$NUITKA_WE_INSTALLED" == true && "$CACHE_BUILD_DATA" == false ]]; then
        echo "  [..] removing nuitka (installed for compilation)"
        uv pip uninstall --python "$PYTHON" --quiet nuitka || true
        NUITKA_WE_INSTALLED=false
    fi

    # ── Clean up build resources (if we installed them) ──────────────

    if [[ "$PYTHON_WE_INSTALLED" == true && "$CACHE_BUILD_DATA" == false ]] && [[ -t 0 ]]; then
        if [[ "$BUILD_PROVIDER" == "micromamba" ]]; then
            echo ""
            echo "  A private Python environment was created in .build/"
            echo "  for this build (~120 MB).  You can keep it (faster"
            echo "  rebuilds) or remove it."
            echo ""
            while true; do
                read -r -p "  Remove .build/ (private Python environment)? [y/N]: " ANSWER
                case "$ANSWER" in
                    y|Y|yes|YES)
                        rm -rf "$SCRIPT_DIR/.build"
                        echo "  [ok]  .build/ removed"
                        break
                        ;;
                    ""|n|N|no|NO)
                        echo "  [ok]  keeping .build/"
                        break
                        ;;
                    *) echo "  Please enter yes or no." ;;
                esac
            done
        elif [[ "$BUILD_PROVIDER" == "homebrew" ]]; then
            echo ""
            echo "  Homebrew Python was installed for this build (~30 MB)."
            echo "  You can keep it (faster rebuilds) or remove it."
            echo ""
            while true; do
                read -r -p "  Uninstall Homebrew Python? [y/N]: " ANSWER
                case "$ANSWER" in
                    y|Y|yes|YES)
                        echo "  [..]  uninstalling python@3.12 ..."
                        brew uninstall python@3.12 || true
                        echo "  [ok]  Homebrew Python removed"
                        break
                        ;;
                    ""|n|N|no|NO)
                        echo "  [ok]  keeping Homebrew Python"
                        break
                        ;;
                    *) echo "  Please enter yes or no." ;;
                esac
            done
        fi
        PYTHON_WE_INSTALLED=false
    fi

    # ── MSVC uninstall prompt (only if we installed it) ──────────────

    if [[ "$MSVC_WE_INSTALLED" == true ]] && [[ -t 0 ]]; then
        echo ""
        echo "  MSVC Build Tools were installed for this build (~1-2 GB)."
        echo "  You can keep them (faster rebuilds) or remove them."
        echo ""
        while true; do
            read -r -p "  Uninstall MSVC Build Tools? [y/N]: " ANSWER
            case "$ANSWER" in
                y|Y|yes|YES)
                    VS_PATH="C:/Program Files/Microsoft Visual Studio/2022/BuildTools"
                    VS_INSTALLER="$VS_PATH/vs_installer.exe"
                    if [[ -f "$VS_INSTALLER" ]]; then
                        echo "  [..]  removing MSVC Build Tools ..."
                        "$VS_INSTALLER" modify --installPath "$VS_PATH" --quiet --remove Microsoft.VisualStudio.Workload.VCTools || true
                    fi
                    echo "  [ok]  MSVC Build Tools removed."
                    echo "       If any files remain, delete: $VS_PATH"
                    break
                    ;;
                ""|n|N|no|NO)
                    echo "  [ok]  keeping MSVC Build Tools"
                    break
                    ;;
                *) echo "  Please enter yes or no." ;;
            esac
        done
    fi

    # ── MinGW uninstall prompt (only if we installed it) ─────────────

    if [[ "$MINGW_WE_INSTALLED" == true ]] && [[ -t 0 ]]; then
        echo ""
        echo "  MSYS2 / MinGW was installed for this build (~800 MB)."
        echo "  You can keep it (faster rebuilds) or remove it."
        echo ""
        while true; do
            read -r -p "  Uninstall MSYS2/MinGW? [y/N]: " ANSWER
            case "$ANSWER" in
                y|Y|yes|YES)
                    echo "  [..]  removing MSYS2 ..."
                    if [[ -f "C:/msys64/uninstall.exe" ]]; then
                        "C:/msys64/uninstall.exe" --yes --quiet || true
                    fi
                    rm -rf "C:/msys64" 2>/dev/null || true
                    echo "  [ok]  MSYS2/MinGW removed."
                    break
                    ;;
                ""|n|N|no|NO)
                    echo "  [ok]  keeping MSYS2/MinGW"
                    break
                    ;;
                *) echo "  Please enter yes or no." ;;
            esac
        done
    fi

    # ── Nuitka download cache cleanup ────────────────────────────────

    case "$HOST_PLATFORM" in
        macos)   NUITKA_CACHE="$HOME/Library/Caches/Nuitka" ;;
        linux)   NUITKA_CACHE="${XDG_CACHE_HOME:-$HOME/.cache}/Nuitka" ;;
        windows) NUITKA_CACHE="${LOCALAPPDATA}/Nuitka" ;;
        *)       NUITKA_CACHE="" ;;
    esac

    if [[ -n "$NUITKA_CACHE" && -d "$NUITKA_CACHE" ]] && [[ -t 0 ]]; then
        SIZE="$(du -sh "$NUITKA_CACHE" 2>/dev/null | cut -f1)"
        echo "  Nuitka downloaded tools during compilation (ccache, etc.)"
        echo "  to speed up future builds. These are stored at:"
        echo "    $NUITKA_CACHE"
        echo "  Current size: ${SIZE:-unknown}"
        echo "  You can safely delete them — Nuitka will re-download"
        echo "  if needed (but keeping them makes rebuilds faster)."
        echo ""
        while true; do
            read -r -p "  Delete Nuitka download cache? [y/N]: " ANSWER
            case "$ANSWER" in
                y|Y|yes|YES)
                    rm -rf "$NUITKA_CACHE"
                    echo "  [ok] deleted $NUITKA_CACHE"
                    break
                    ;;
                ""|n|N|no|NO)
                    echo "  [ok] keeping cache"
                    break
                    ;;
                *) echo "  Please enter yes or no." ;;
            esac
        done
        echo ""
    fi

    # ── Full build: remove extra deps if we installed them ───────────
    if [[ "$_EXTRAS_WE_INSTALLED" == true ]]; then
        echo "  [..]  removing extra deps installed for full build ..."
        uv pip uninstall --python "$PYTHON" --quiet pynput pyautogui pyperclip || true
        _EXTRAS_WE_INSTALLED=false
    fi
fi
