"""CLI command to report system information relevant to STT-Flow behaviour."""

import os
import platform
import subprocess
import sys
from pathlib import Path


def run(config_path: str | None = None) -> None:
    """Print system information to stdout."""
    _section("Platform")
    _print("OS", f"{platform.system()} {platform.release()}")
    _print("Arch", platform.machine())
    _print("Python", platform.python_version())

    _section("Display")
    session = os.environ.get("XDG_SESSION_TYPE", "unknown")
    _print("Session type", session)
    wayland_display = os.environ.get("WAYLAND_DISPLAY", "")
    _print("WAYLAND_DISPLAY", wayland_display or "(not set)")
    if session == "x11" or not wayland_display:
        display = os.environ.get("DISPLAY", "(not set)")
        _print("DISPLAY", display)

    _section("Desktop Environment")
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "")
    session_desktop = os.environ.get("GDMSESSION", "")
    _print("XDG_CURRENT_DESKTOP", desktop or "(not set)")
    _print("GDMSESSION", session_desktop or "(not set)")
    detected_de = _detect_de()
    _print("Detected", detected_de or "(unknown)")

    _section("Portal (GlobalShortcuts)")
    _probe_portal()

    _section("RemoteDesktop Portal")
    _probe_remote_desktop()

    _section("Typing Backends")
    _check_tool("wtype", "Wayland typing")
    _check_tool("xdotool", "X11 typing")
    _check_tool("ydotool", "Universal typing")
    _check_tool("gdbus", "D-Bus CLI")
    _check_tool("busctl", "D-Bus CLI (systemd)")
    _check_tool("gsettings", "GSettings CLI")

    de = _detect_de()
    if de == "GNOME":
        _section("GNOME Keyboard Settings")
        _gnome_keyboard_settings()
        _section("GNOME Custom Shortcuts")
        _gnome_custom_shortcuts()
    elif de == "KDE":
        _section("KDE Info")
        _kde_info()

    _section("C Speedups")
    try:
        from .recorder import has_c, C_PROFILE
        if has_c():
            _print("Status", f"available (profile: {C_PROFILE})")
        else:
            _print("Status", "not available")
    except Exception:
        _print("Status", "error checking")

    _section("Compositor Config Files")
    wf_ini = Path.home() / ".config" / "wayfire.ini"
    labwc_xml = Path.home() / ".config" / "labwc" / "rc.xml"
    for p in [wf_ini, labwc_xml]:
        _print(p.name, "found" if p.exists() else "not found")

    if wf_ini.exists():
        try:
            from .hotkey.wayland.labwc import detect_wayfire_capabilities
            wf_caps = detect_wayfire_capabilities()
            _print("Wayfire caps", str(wf_caps))
        except Exception as exc:
            _print("Wayfire caps", f"error: {exc}")

    _section("Config")
    try:
        from . import config as cfg_mod
        path = cfg_mod.get_path(config_path)
        _print("Path", str(path))
        _print("Exists", "yes" if path.exists() else "no")
    except Exception as exc:
        _print("Error", str(exc))


def _section(title: str) -> None:
    print(f"\n{'=' * 48}")
    print(f"  {title}")
    print(f"{'=' * 48}")


def _print(label: str, value: str) -> None:
    print(f"  {label:30s} {value}")


def _detect_de() -> str | None:
    """Rough DE detection matching portal.py's _detect_desktop_environment."""
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
    session = os.environ.get("DESKTOP_SESSION", "").lower()
    gdm = os.environ.get("GDMSESSION", "").lower()
    if "kde" in desktop or "plasma" in session:
        return "KDE"
    if "gnome" in desktop or "gnome" in session or "gnome" in gdm:
        return "GNOME"
    return None


def _probe_portal() -> None:
    try:
        import asyncio
        from .hotkey.wayland.portal import PortalBackend, _PORTAL_IFACE, _PORTAL_BUS_NAME
        async def _probe():
            from dbus_fast.aio import MessageBus
            from dbus_fast import BusType
            bus = await MessageBus(bus_type=BusType.SESSION).connect()
            try:
                ok, ver = await PortalBackend.probe_interface(bus)
                _print("Available", "yes" if ok else "no")
                if ok:
                    _print("Version", str(ver))
            finally:
                bus.disconnect()
        asyncio.run(_probe())
    except Exception as exc:
        _print("Available", f"error: {exc}")


def _probe_remote_desktop() -> None:
    try:
        from .paste._remote_desktop import RemoteDesktopInjector
        ok = RemoteDesktopInjector.check_available()
        _print("Available", "yes" if ok else "no")
    except Exception as exc:
        _print("Available", f"error: {exc}")


def _check_tool(tool: str, label: str) -> None:
    try:
        r = subprocess.run(["which", tool], capture_output=True)
        _print(label, f"found at {r.stdout.decode().strip()}" if r.returncode == 0 else "not found")
    except Exception:
        _print(label, "not found")


def _gnome_custom_shortcuts() -> None:
    try:
        r = subprocess.run(
            ["gsettings", "get", "org.gnome.settings-daemon.plugins.media-keys", "custom-keybindings"],
            capture_output=True, text=True, timeout=2,
        )
        if r.returncode == 0:
            paths = r.stdout.strip()
            _print("Custom bindings", paths if paths != "@as []" else "(none)")
        else:
            _print("Custom bindings", "not accessible")
    except Exception as exc:
        _print("Custom bindings", f"error: {exc}")


def _kde_info() -> None:
    _print("Notes", "KDE uses the GlobalShortcuts portal (see Portal section above)")
    # Check for kconfig if available
    for cfg in [Path.home() / ".config" / "kglobalshortcutsrc",
                Path.home() / ".config" / "khotkeysrc"]:
        _print("  Config", f"{cfg.name}: {'exists' if cfg.exists() else 'not found'}")


def _gnome_keyboard_settings() -> None:
    for key in ("delay", "repeat-interval"):
        try:
            r = subprocess.run(
                ["gsettings", "get", "org.gnome.desktop.peripherals.keyboard", key],
                capture_output=True, text=True, timeout=2,
            )
            if r.returncode == 0:
                _print(f"  {key}", r.stdout.strip())
            else:
                _print(f"  {key}", "not accessible")
        except Exception as exc:
            _print(f"  {key}", f"error: {exc}")
