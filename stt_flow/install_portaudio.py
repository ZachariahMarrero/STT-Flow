"""Download and configure a system-free PortAudio library.

On Debian/Ubuntu this downloads the ``libportaudio2`` package and
extracts it to a local directory, then sets ``portaudio_lib_path``
in the STT-Flow config — no ``sudo`` required.
"""

import logging
import os
import platform
import subprocess
import sys
import tempfile
from pathlib import Path

from . import config as cfg_module

log = logging.getLogger(__name__)


def install(config_path: str | None = None) -> None:
    """Download/extract PortAudio and update config.

    Returns normally on success, calls ``sys.exit(1)`` on failure.
    """
    system = platform.system()

    if system == "Linux":
        _install_linux(config_path)
    elif system == "Darwin":
        print(
            "\n  On macOS, install PortAudio with Homebrew:\n"
            "    brew install portaudio\n"
            "\n  Then re-run the client."
        )
        sys.exit(1)
    elif system == "Windows":
        print(
            "\n  PortAudio is bundled with the sounddevice package on Windows.\n"
            "  Just re-run the client."
        )
        sys.exit(0)
    else:
        print(f"\n  Unsupported platform: {system}")
        print("  Please install PortAudio manually using your system package manager.")
        sys.exit(1)


def _install_linux(config_path: str | None = None) -> None:
    """Download and extract libportaudio2 on Debian/Ubuntu."""
    _check_cmd("apt", "apt is required to download the PortAudio package")
    _check_cmd("dpkg-deb", "dpkg-deb is required to extract the package")

    dest = Path.home() / ".local" / "share" / "stt-flow" / "portaudio"
    dest.mkdir(parents=True, exist_ok=True)

    print(f"  Downloading libportaudio2 ...")
    try:
        subprocess.run(
            ["apt", "download", "libportaudio2"],
            cwd=str(dest), capture_output=True, text=True, check=True,
        )
    except subprocess.CalledProcessError as exc:
        print(f"  Download failed: {exc.stderr.strip() or exc.stdout.strip()}")
        sys.exit(1)

    debs = list(dest.glob("libportaudio2_*.deb"))
    if not debs:
        print("  Downloaded file not found — expected libportaudio2_*.deb")
        sys.exit(1)

    deb_path = debs[0]
    print(f"  Extracting {deb_path.name} ...")
    extract_dir = dest / "extracted"
    extract_dir.mkdir(exist_ok=True)
    try:
        subprocess.run(
            ["dpkg-deb", "-x", str(deb_path), str(extract_dir)],
            check=True, capture_output=True, text=True,
        )
    except subprocess.CalledProcessError as exc:
        print(f"  Extraction failed: {exc.stderr.strip()}")
        sys.exit(1)

    # Find libportaudio.so.2 in the extracted tree.
    lib_paths = list(extract_dir.rglob("libportaudio.so.2"))
    if not lib_paths:
        print("  Could not find libportaudio.so.2 in the extracted package.")
        sys.exit(1)

    lib_path = str(lib_paths[0].resolve())
    print(f"  Found: {lib_path}")

    # Set the config key.
    cfg_module.set_key("portaudio_lib_path", lib_path, custom=config_path)
    print(f"  Set portaudio_lib_path in config.")
    print(f"\n  PortAudio is ready.  Re-run the client.")


def _check_cmd(cmd: str, msg: str) -> None:
    if subprocess.run(["which", cmd], capture_output=True).returncode != 0:
        print(f"  Required command not found: {cmd}")
        print(f"  {msg}")
        sys.exit(1)
