"""Wayland backend for STT-Flow (thin wrapper).

Delegates to the wayland/ subpackage which probes the GlobalShortcuts
portal and falls back to compositor-specific mechanisms (Labwc, Wayfire)
when the portal is unavailable.
"""

from .wayland.manager import WaylandManager, capture_hotkey as _capture_hotkey


def create_listener(*args, **kwargs):
    return WaylandManager(*args, **kwargs)

