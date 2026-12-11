# How to compile stt-flow

## Quickstart 
`scripts/compile.sh` is a script designed to handle as much of
the setup automatically as possible — platform detection, compiler selection,
dependency installation, compilation, and cleanup. 
This HOWTO covers that process if you'd like to compile manually. 

**macOS — Gatekeeper quarantine**

If you download the project through a browser (e.g. as a ZIP of the repo),
macOS may mark the extracted files with a quarantine flag. When the
quarantine flag is set, Gatekeeper will block the scripts from running.

If you used `git clone` instead, a normal git clone does not trigger the
quarantine flag, so no action should be needed.

To check whether any files in the project are currently quarantined, run
this from the project root:

```bash
xattr -lr . | grep -B 1 'com.apple.quarantine'
```

If any lines are printed, quarantine is active. Clear it with:

```bash
xattr -dr com.apple.quarantine .
```

**Executable permissions**

If `.sh` files are not executable (e.g. `scripts/compile.sh`), that can also
be an artifact of how the files were downloaded. Make them executable with:

```bash
chmod +x scripts/compile.sh
```


## Build the C speedups

The C speedups accelerate audio resampling and WAV encoding. Without them
the pure-Python fallback is used (still works, just slower).

From the project root:

```bash
# Install a C compiler if needed
# MSYS2 (UCRT64):  pacman -S mingw-w64-ucrt-x86_64-gcc
# Linux:            sudo apt install gcc
# macOS:            xcode-select --install

# Build both speedup variants
python tools/build_speedups.py safe
python tools/build_speedups.py native
```

Output files land in `stt_flow/`:
- `_speedups_safe_windows_amd64.dll`   (portable, any CPU)
- `_speedups_native_windows_amd64.dll` (optimized for your machine)

The client loads `native` first, then falls back to `safe`, then pure Python.

## Build the executable (Nuitka)

Install Nuitka:

```bash
pip install nuitka
```

Then compile. The full optimized command:

```bash
python -m nuitka --onefile --output-dir=dist \
    --lto=yes \
    --python-flag="-O" \
    --python-flag=no_docstrings \
    --python-flag=no_warnings \
    --include-package=stt_flow \
    --include-data-files=stt_flow/_speedups*.dll=stt_flow/ \
    --include-data-files=stt_flow/_speedups*.so=stt_flow/ \
    --experimental=force-dependencies-pefile \
    --include-windows-runtime-dlls=no \
    --onefile-cache-mode=cached \
    --onefile-tempdir-spec='{CACHE_DIR}/stt-flow' \
    --product-version=1.0 \
    --file-description="STT-Flow voice dictation" \
    --remove-output \
    --output-filename=stt-flow.exe \
    run.py
```

### Breakdown of flags

| Flag | What it does |
|---|---|
| `--onefile` | Single .exe, no folder |
| `--lto=yes` | Link-time optimization (smaller/faster) |
| `--python-flag=-O` | Strip assert statements |
| `--python-flag=no_docstrings` | Strip docstrings |
| `--python-flag=no_warnings` | Suppress Python warnings |
| `--include-package=client` | Bundle the client package |
| `--include-data-files=...` | Bundle the C speedup DLLs |
| `--experimental=force-dependencies-pefile` | Use pefile instead of old Dependency Walker |
| `--include-windows-runtime-dlls=no` | Don't bundle Windows CRT (already installed) |
| `--onefile-cache-mode=cached` | Cache extracted payload for faster startup |
| `--remove-output` | Clean up build artifacts |

### Minimal command (if you don't need the optimizations)

```bash
python -m nuitka --onefile --output-dir=dist \
    --include-package=client \
    run.py
```

## RAM usage

| Build | Runtime RSS |
|---|---|
| Python (uncompiled) | ~42 MB |
| Compiled, no C speedups | ~68 MB |
| Compiled + C speedups | ~55 MB |

The C speedups actually *reduce* memory by ~13 MB — the native code avoids
allocating Python-level intermediate buffers during resample/encode.
Compiled Python baseline is higher than uncompiled because the runtime
and native libraries are baked into the executable.
