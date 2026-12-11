"""Wayland shortcut manager for STT-Flow.

Orchestrates between the GlobalShortcuts portal backend and the
compositor-specific fallback (Labwc, Wayfire, etc.).  Implements the
listener interface expected by stt_flow.hotkey.
"""

import asyncio
import logging
import os
import sys
import threading
import time

from ..keys import Key
from .portal import PortalBackend, PortalError, portal_shortcut_from_hotkey, _SHORTCUT_ID, _portal_action, _detect_desktop_environment
from .gnome import GnomeBackend, _check_tools as _gnome_tools_available
from .labwc import LabwcBackend, detect_compositor, config_instructions
from .._input_helpers import (
    parse_typed_hotkey as _parse_typed_hotkey,
    read_single_key as _read_single_key,
    fallback_typed as _fallback_typed,
)

log = logging.getLogger(__name__)


def create_listener(on_press=None, on_release=None, hotkey=None,
                    on_wayland_shortcut=None, setup_mode=False,
                  wayland_globalshortcuts_startup_reconciliation_enabled=True,
                  wayland_globalshortcuts_startup_auto_reconfigure=True,
                    **kwargs):
    return WaylandManager(
        on_press=on_press,
        on_release=on_release,
        on_wayland_shortcut=on_wayland_shortcut,
        hotkey=hotkey,
        setup_mode=setup_mode,
        wayland_globalshortcuts_startup_reconciliation_enabled=wayland_globalshortcuts_startup_reconciliation_enabled,
    )


class WaylandManager:
    """Coordinates Wayland shortcut registration and event delivery.

    Probes the GlobalShortcuts portal on start.  If available, uses it
    for low-latency shortcut signals.  Otherwise falls back to the
    DBusControlService, which receives commands from compositor
    keybindings (Labwc rc.xml, Wayfire ini, etc.).
    """

    def __init__(self, on_press=None, on_release=None,
                 on_wayland_shortcut=None, hotkey=None, setup_mode=False,
                 extra_bindings=None, on_action=None, toggle_mode=True,
                 command_xml_path="", labwc_repeat_rate=0,
                  labwc_overwrite_repeat=False, labwc_repeat_delay=-1,
                  labwc_overwrite_repeat_delay=False,
                  portal_timeout=2,
                   wayland_globalshortcuts_startup_reconciliation_enabled=True,
                   wayland_globalshortcuts_startup_auto_reconfigure=True,
                   wayland_create_desktop_entry_file=True,
                  wayland_portal_app_id: str = "org.sttflow.STTFlow",
                  wayland_globalshortcuts_exit_on_sync_failure: bool = False,
                  wayland_globalshortcuts_trigger_template: str = "",
                  wayland_globalshortcuts_trigger_placeholder: str = "{key}",
                  wayland_globalshortcuts_strict_trigger_matching: bool = False,
                   wayland_globalshortcuts_reconfigure_delay_ms: int = 500,
                   use_globalshortcuts_when_available: bool = True,
                   wayland_backend: str = "",
                   **kwargs):
        self._on_press = on_press
        self._on_release = on_release
        self._portal_timeout = portal_timeout
        self._on_wayland_shortcut = on_wayland_shortcut
        self._hotkey = hotkey
        self._setup_mode = setup_mode
        self._extra_bindings = extra_bindings or {}
        self._on_action = on_action
        self._toggle_mode = toggle_mode
        self._command_xml_path = command_xml_path
        self._labwc_repeat_rate = labwc_repeat_rate
        self._labwc_overwrite_repeat = labwc_overwrite_repeat
        self._labwc_repeat_delay = labwc_repeat_delay
        self._labwc_overwrite_repeat_delay = labwc_overwrite_repeat_delay
        self._reconciliation_enabled = wayland_globalshortcuts_startup_reconciliation_enabled
        self._startup_auto_reconfigure = wayland_globalshortcuts_startup_auto_reconfigure
        self._create_desktop_entry = wayland_create_desktop_entry_file
        self._app_id = wayland_portal_app_id
        self._exit_on_fail = wayland_globalshortcuts_exit_on_sync_failure
        self._trigger_template = wayland_globalshortcuts_trigger_template
        self._trigger_placeholder = wayland_globalshortcuts_trigger_placeholder
        self._strict_matching = wayland_globalshortcuts_strict_trigger_matching
        self._reconfigure_delay = wayland_globalshortcuts_reconfigure_delay_ms / 1000.0
        self._use_globalshortcuts = use_globalshortcuts_when_available
        self._wayland_backend = wayland_backend

        self._thread = None
        self._loop = None
        self._stop_event = None
        self._running = False
        self._ready = False
        self._ready_done = threading.Event()
        self._error = None
        self._backend = None
        self._bus = None
        self._caps = {}
        self._portal_ver = 0

    def resync(self, hotkey=None, extra_bindings=None, toggle_mode=None):
        """Re-sync backend shortcuts after config changes (mode toggle, etc.)"""
        if self._backend and hasattr(self._backend, "resync"):
            self._backend.resync(hotkey=hotkey, extra_bindings=extra_bindings,
                                 toggle_mode=toggle_mode)

    @property
    def ready(self):
        return self._ready

    @property
    def error(self):
        return self._error

    @property
    def capabilities(self):
        return self._caps

    def wait_ready(self, timeout=None):
        """True if registered; False on timeout/normal stop; raises on error."""
        if not self._ready_done.wait(timeout):
            return False
        if self._error is not None:
            raise self._error
        return self._ready

    def start(self):
        if self.is_alive:
            return
        self._ready_done.clear()
        self._error = None
        self._ready = False
        self._running = True
        self._held = False
        self._thread = threading.Thread(target=self._run_async, daemon=True,
                                        name="stt-flow-wayland")
        self._thread.start()

    def stop(self):
        self._running = False
        loop = self._loop
        stop_ev = self._stop_event
        if loop is not None and stop_ev is not None and loop.is_running():
            try:
                loop.call_soon_threadsafe(stop_ev.set)
            except RuntimeError:
                pass

    @property
    def is_alive(self):
        return self._thread is not None and self._thread.is_alive()

    def join(self, timeout=None):
        if self._thread is not None:
            self._thread.join(timeout)

    def wait_stopped(self, timeout=None):
        """Compatibility shim — same as join()."""
        self.join(timeout=timeout)
        return not self.is_alive

    def reconfigure_shortcuts(self, timeout: float = 30,
                               new_hotkey: str | None = None,
                               new_extra_bindings: dict | None = None) -> str | None:
        """Reconfigure shortcuts at runtime.

        **Portal v2+:** opens the desktop's native shortcut editor.  The
        user edits their shortcuts in the DE's UI; changes are reported
        back via ``ShortcutsChanged``.

        **Portal v1:** uses the two-session workaround to programmatically
        update KDE's saved assignments.  Requires *new_hotkey* and
        *new_extra_bindings* — the caller must pass the new configuration
        that the user chose inside STT-Flow.

        This is thread-safe: it dispatches work onto the internal asyncio
        event loop.

        Returns the new main hotkey in STT-Flow format when updated,
        or ``None`` on timeout / error / unsupported backend.
        """
        if not isinstance(self._backend, PortalBackend):
            log.warning("Reconfigure only supported with portal backend")
            return None
        if self._loop is None or not self._loop.is_running():
            log.warning("Reconfigure: event loop not running")
            return None
        future = asyncio.run_coroutine_threadsafe(
            self._reconfigure_shortcuts(timeout=timeout,
                                        new_hotkey=new_hotkey,
                                        new_extra_bindings=new_extra_bindings),
            self._loop,
        )
        try:
            return future.result(timeout + 5)
        except Exception as exc:
            log.error("Reconfigure failed: %s", exc)
            return None

    def set_hotkey_active(self, active: bool):
        """Enable or disable the main dictation hotkey in the portal.

        When *active* is False, the main hotkey is removed from the
        registered shortcut set — the key is released for other apps.
        When True, it is re-registered with its configured trigger.

        Fire-and-forget (non-blocking).  The ``_paused`` flag is set
        synchronously by the caller, so subsequent hotkey presses are
        immediately ignored regardless of portal state.
        """
        if self._loop is None or not self._loop.is_running():
            log.warning("set_hotkey_active: event loop not running")
            return
        if isinstance(self._backend, PortalBackend):
            pass  # handled below
        elif hasattr(self._backend, "set_hotkey_active"):
            self._backend.set_hotkey_active(active)
            return
        else:
            log.debug("set_hotkey_active: not a portal/GNOME backend, ignoring")
            return

        new_hk = self._hotkey if active else ""
        future = asyncio.run_coroutine_threadsafe(
            self._backend.reconfigure_v1(
                new_hotkey=new_hk,
                new_extra_bindings=self._extra_bindings if active else {},
            ),
            self._loop,
        )
        future.add_done_callback(
            lambda f: log.info("Hotkey %sactivated",
                               "" if active else "de")
            if not f.exception() else
            log.error("set_hotkey_active(%s) failed: %s", active, f.exception())
        )

    async def _reconfigure_shortcuts(self, timeout: float = 30,
                                      new_hotkey: str | None = None,
                                      new_extra_bindings: dict | None = None) -> str | None:
        """Coroutine: reconfigure shortcuts (v2 editor or v1 workaround).

        Returns the new main hotkey in STT-Flow format (e.g.
        ``<ctrl>+<shift>+space``) when the user changed it via the
        v2 editor, or the passed *new_hotkey* for v1.  Returns None
        on timeout / failure / no change.
        """
        try:
            if self._portal_ver >= 2:
                # Portal v2: open the desktop's native shortcut editor.
                self._backend.clear_shortcuts_changed()
                await self._backend.configure_shortcuts()
                changed = await self._backend.wait_shortcuts_changed(timeout=timeout)
                if not changed:
                    return None
                shortcuts = await self._backend.list_shortcuts()
                log.info("Shortcuts reconfigured via editor (%d shortcut(s))", len(shortcuts))
                # Extract the new main trigger from the portal response.
                for sid, props in shortcuts:
                    if sid == _SHORTCUT_ID:
                        trigger = props.get("trigger", "")
                        if trigger:
                            stt = _portal_accel_to_stt(trigger)
                            if stt:
                                self._hotkey = stt
                                log.info("Main hotkey updated to %r via editor", stt)
                                return stt
                        break
                log.warning("Could not read new main hotkey from portal response")
                return None
            else:
                # Portal v1: two-session programmatic workaround.
                if new_hotkey is None:
                    log.warning("reconfigure v1 requires new_hotkey")
                    return None
                await self._backend.reconfigure_v1(
                    new_hotkey=new_hotkey,
                    new_extra_bindings=new_extra_bindings or {},
                )
                self._hotkey = new_hotkey
                log.info("Shortcuts reconfigured via v1 workaround")
                return new_hotkey
        except Exception as exc:
            log.error("_reconfigure_shortcuts failed: %s", exc)
            return None

    def _on_shortcut(self, activated):
        """Called by whichever backend is active when a shortcut fires."""
        self._held = activated
        if self._on_wayland_shortcut is not None:
            try:
                self._on_wayland_shortcut(activated)
            except Exception:
                log.exception("Wayland shortcut callback failed")
        callback = self._on_press if activated else self._on_release
        if callback is not None:
            try:
                callback(Key.space)
            except Exception:
                log.exception("Wayland legacy callback failed")

    def _run_async(self):
        loop = asyncio.new_event_loop()
        self._loop = loop
        self._stop_event = asyncio.Event()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._run())
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            self._error = exc
            log.exception("Wayland backend failed")
            print("\n  Wayland backend failed — D-Bus communication unavailable.", file=sys.stderr)
            print("  The client will continue without hotkey support.", file=sys.stderr)
            print("  Close this window or press Ctrl+C to exit.", file=sys.stderr)
        finally:
            self._running = False
            self._ready = False
            self._ready_done.set()
            loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()
            self._loop = None
            self._stop_event = None
            asyncio.set_event_loop(None)

    async def _run(self):
        from dbus_fast import BusType
        from dbus_fast.aio import MessageBus
        import time as _time

        if not self._running:
            return
        _t0 = _time.monotonic()

        bus = await MessageBus(bus_type=BusType.SESSION).connect()
        log.debug("_run: D-Bus connected  (+%.2fs)", _time.monotonic() - _t0)
        self._bus = bus
        try:
            # Probe portal unless backend explicitly overridden.
            if self._wayland_backend:
                portal_ok, portal_ver = False, 0
                log.debug("_run: backend overridden to %s — skipping portal probe", self._wayland_backend)
            else:
                portal_ok, portal_ver = await PortalBackend.probe_interface(bus, self._portal_timeout)
                log.debug("_run: portal probed (%s, v%d)  (+%.2fs)",
                          portal_ok, portal_ver, _time.monotonic() - _t0)

            # Ensure a .desktop entry exists so GNOME's portal can
            # identify our application.
            if self._create_desktop_entry:
                try:
                    from .portal import ensure_desktop_entry
                    ensure_desktop_entry(self._app_id)
                except Exception as exc:
                    log.debug("Could not create desktop entry: %s", exc)

            # Apply backend override.
            if self._wayland_backend == "portal":
                portal_ok, portal_ver = True, 2
            elif self._wayland_backend:
                portal_ok = False  # skip portal, fall through to override dispatch below

            if portal_ok and self._use_globalshortcuts:
                self._backend = PortalBackend(
                    on_shortcut=self._on_shortcut,
                    hotkey=self._hotkey,
                    extra_bindings=self._extra_bindings,
                    on_action=self._on_action,
                    portal_version=portal_ver,
                    auto_sync=self._reconciliation_enabled,
                    auto_reconfigure=self._startup_auto_reconfigure,
                    app_id=self._app_id,
                    exit_on_fail=self._exit_on_fail,
                    trigger_template=self._trigger_template,
                    trigger_placeholder=self._trigger_placeholder,
                    strict_matching=self._strict_matching,
                    reconfigure_delay=self._reconfigure_delay,
                )
                self._portal_ver = portal_ver
                await self._backend.start(bus, self._stop_event)
                self._caps = {"press": True, "release": True, "repeatable": False}
                log.debug("_run: portal backend started  (+%.2fs)", _time.monotonic() - _t0)
                log.info("Using GlobalShortcuts portal backend")
            elif (self._wayland_backend == "gnome"
                  or (not self._wayland_backend
                      and _detect_desktop_environment() == "gnome"
                      and _gnome_tools_available())):
                self._backend = GnomeBackend(
                    on_shortcut=self._on_shortcut,
                    hotkey=self._hotkey,
                    extra_bindings=self._extra_bindings,
                    on_action=self._on_action,
                    toggle_mode=self._toggle_mode,
                )
                await self._backend.start(bus)
                self._caps = self._backend.capabilities
                log.debug("_run: GNOME backend started  (+%.2fs)", _time.monotonic() - _t0)
                log.info("Using GNOME native shortcut backend")
            elif self._wayland_backend == "dbus_only":
                from .control import DBusControlService
                self._backend = _DbusOnlyBackend(
                    on_shortcut=self._on_shortcut,
                    hotkey=self._hotkey,
                    extra_bindings=self._extra_bindings,
                    on_action=self._on_action,
                )
                await self._backend.start(bus)
                self._caps = self._backend.capabilities
                log.debug("_run: D-Bus-only backend started  (+%.2fs)", _time.monotonic() - _t0)
                log.info("Using D-Bus-only backend (manual shortcut registration)")
            else:
                if self._wayland_backend and self._wayland_backend not in ("labwc", "wayfire", ""):
                    log.warning("Requested backend %r not available — falling back to Labwc",
                                self._wayland_backend)
                self._backend = LabwcBackend(
                    on_shortcut=self._on_shortcut,
                    hotkey=self._hotkey,
                    extra_bindings=self._extra_bindings,
                    on_action=self._on_action,
                    toggle_mode=self._toggle_mode,
                    command_xml_path=self._command_xml_path,
                    labwc_repeat_rate=self._labwc_repeat_rate,
                    labwc_overwrite_repeat=self._labwc_overwrite_repeat,
                    labwc_repeat_delay=self._labwc_repeat_delay,
                    labwc_overwrite_repeat_delay=self._labwc_overwrite_repeat_delay,
                )
                log.debug("_run: LabwcBackend created  (+%.2fs)", _time.monotonic() - _t0)
                await self._backend.start(bus)
                log.debug("_run: LabwcBackend started  (+%.2fs)", _time.monotonic() - _t0)
                self._caps = self._backend.capabilities
                log.debug("_run: caps captured  (+%.2fs)", _time.monotonic() - _t0)
                log.debug("Using compositor fallback backend (detected: %s)",
                          self._backend.compositor or "unknown")

            self._ready = True
            self._ready_done.set()
            await self._stop_event.wait()
        finally:
            if self._backend:
                try:
                    await self._backend.stop()
                except Exception:
                    log.debug("Backend stop failed", exc_info=True)
            self._backend = None
            if self._bus:
                self._bus.disconnect()
            self._bus = None


def capture_hotkey(timeout: float = 10, hotkey: str | None = None,
                   use_portal_editor: bool = False,
                   extra_bindings: dict | None = None) -> str | None:
    """Detect the user's desired hotkey combination.

    By default, uses terminal interactive capture: the user presses their
    desired key combination, the client displays what was detected, and
    the user confirms (Enter), retries (R), or enters it manually (M).

    When *use_portal_editor* is True **and** the GlobalShortcuts portal
    v2+ is available, opens the desktop's native shortcut editor instead
    (``ConfigureShortcuts``).

    Returns a hotkey string like ``<ctrl>+<shift>+space`` or None on
    timeout / cancellation.
    """
    import asyncio

    # Portal v2 editor path — only when explicitly opted in.
    portal_editor_was_opened = False
    if use_portal_editor:
        async def _capture_via_portal():
            nonlocal portal_editor_was_opened
            from dbus_fast import BusType
            from dbus_fast.aio import MessageBus

            bus = await MessageBus(bus_type=BusType.SESSION).connect()
            try:
                ok, ver = await PortalBackend.probe_interface(bus)
                if not ok or ver < 2:
                    return None

                portal_editor_was_opened = True

                # ── Phase 1: Discovery session ──
                # Create a session WITHOUT calling BindShortcuts, so the
                # portal returns previously persisted shortcuts for our app.
                discovery = PortalBackend(
                    hotkey="",
                    extra_bindings={},
                    portal_version=2,
                    auto_sync=False,
                    quiet=True,
                )
                await discovery.start(bus, bind_shortcuts=False)
                raw_shortcuts = await discovery.list_shortcuts()
                log.info("capture_hotkey: discovery ListShortcuts returned %d shortcut(s)",
                          len(raw_shortcuts))
                for _sid, _props in raw_shortcuts:
                    log.info("capture_hotkey:   shortcut '%s' props: %s", _sid, _props)

                # Find the persisted main hotkey, if any.
                portal_hotkey_stt = None
                for sid, props in raw_shortcuts:
                    if sid == _SHORTCUT_ID:
                        trigger = props.get("trigger") or props.get("preferred_trigger", "")
                        if not trigger:
                            trigger = props.get("trigger_description", "")
                        log.info("capture_hotkey: raw main shortcut trigger = %r", trigger)
                        portal_hotkey_stt = _portal_accel_to_stt(trigger)
                        break

                # Close the discovery session before opening any editor.
                await discovery.stop()

                log.info("capture_hotkey: parsed portal main hotkey = %r", portal_hotkey_stt)
                log.info("capture_hotkey: client configured hotkey = %r", hotkey)

                # Check extra bindings: build the set of portal shortcut IDs
                # that the client expects, then see which are present.
                _portal_extra = {
                    pname: hotkey_str
                    for action_id, hotkey_str in (extra_bindings or {}).items()
                    if (pname := _portal_action(action_id))
                }
                extra_mismatches = []
                portal_extra_ids = {sid for sid, _ in raw_shortcuts}
                for pname, expected_hotkey in _portal_extra.items():
                    if pname not in portal_extra_ids:
                        extra_mismatches.append(pname)
                        log.info("capture_hotkey: extra binding %s (%s) missing from portal",
                                 pname, expected_hotkey)

                # ── Phase 2: Decision ──
                # Check if all portal shortcuts are inactive (empty triggers).
                # If so, treat it the same as having nothing — pre-bind defaults.
                all_inactive = (
                    raw_shortcuts
                    and all(
                        not props.get("trigger")
                        and not props.get("preferred_trigger")
                        and not props.get("trigger_description")
                        for _sid, props in raw_shortcuts
                    )
                )
                log.debug("capture_hotkey: all_inactive=%s (raw_shortcuts=%d)",
                          all_inactive, len(raw_shortcuts))
                if all_inactive:
                    log.info("capture_hotkey: all shortcuts inactive")
                    print(
                        "\n  All shortcuts are currently inactive."
                        "\n  In the portal editor, if an entry shows 'No active Shortcuts',"
                        "\n  click the entry to reveal the hotkey box, select your desired"
                        "\n  key, and click Apply to save each one."
                    )
                    return await _open_portal_editor(
                        None, bus, hotkey or "", timeout,
                        extra_bindings=extra_bindings,
                    )

                if portal_hotkey_stt and not extra_mismatches:
                    if not hotkey:
                        # Client has no hotkey, but the portal has a persisted one
                        # and all extra bindings match.
                        return await _resolve_portal_capture(
                            None, bus, portal_hotkey_stt, timeout,
                            extra_bindings=extra_bindings,
                        )
                    if portal_hotkey_stt == hotkey:
                        log.info("Portal shortcut already matches configured hotkey")
                        return hotkey
                    # Falls through — main mismatch, open editor.

                if extra_mismatches:
                    log.info("capture_hotkey: %d extra binding(s) missing from portal — opening editor",
                             len(extra_mismatches))

                # ── Phase 3: Open editor if needed ──
                # If the portal has nothing at all for this app, pre-bind with
                # our defaults so the editor shows entries the user can tweak.
                if not raw_shortcuts:
                    bind_hotkey = hotkey or "CTRL+SHIFT+SPACE"
                    log.info("capture_hotkey: portal empty — binding defaults before editor")
                    return await _open_portal_editor(
                        None, bus, bind_hotkey, timeout,
                        extra_bindings=extra_bindings,
                    )
                return await _open_portal_editor(None, bus, hotkey or "", timeout,
                                                  extra_bindings=extra_bindings)

            finally:
                bus.disconnect()

        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            result = loop.run_until_complete(_capture_via_portal())
            loop.close()
            asyncio.set_event_loop(None)
            if result:
                return result
            if portal_editor_was_opened:
                return None
        except KeyboardInterrupt:
            try:
                print("\n  Cancelled.")
            except BaseException:
                pass
            return None
        except Exception as exc:
            log.debug("Portal v2 capture failed: %s", exc)

    # Terminal capture with confirmation loop.
    result = _capture_terminal(timeout)
    while result is not None:
        sys.stdout.write(f"\n  Detected: {result}\n")
        sys.stdout.write("  (Note: Ctrl+I = Tab, Ctrl+M = Enter, etc.\n")
        sys.stdout.write("   Use [M]anual if the combo looks wrong.)\n")
        sys.stdout.write("  [Enter] Accept  [R]etry  [M]anual  [C]ancel\n  ")
        sys.stdout.flush()
        try:
            choice = _read_single_key()
        except (KeyboardInterrupt, EOFError):
            print("\nExiting.")
            sys.exit(0)
        if not choice or choice == "\n" or choice == "\r":
            return result
        if choice == "r":
            result = _capture_terminal(timeout)
            continue
        if choice == "m":
            result = _fallback_typed()
            return result
        if choice == "c":
            return None
        # Unrecognized key — loop back and show prompt again.
    return result


async def _resolve_portal_capture(backend, bus, portal_hotkey_stt, timeout,
                                   extra_bindings: dict | None = None):
    """Client has no hotkey but portal already has one — offer to adopt."""
    print(f"\n  Portal already has a shortcut registered for STT-Flow:")
    print(f"    {portal_hotkey_stt}")
    try:
        choice = input("  Would you like to use this shortcut? [Y/n] ").strip().lower()
    except (KeyboardInterrupt, EOFError):
        print("\n  Cancelled.")
        return None
    if choice in ("", "y", "yes"):
        print(f"  Adopted: {portal_hotkey_stt}")
        return portal_hotkey_stt
    print()
    # User declined — open the editor so they can change it.
    return await _open_portal_editor(backend, bus, portal_hotkey_stt, timeout,
                                      extra_bindings=extra_bindings)


async def _open_portal_editor(backend, bus, current_hotkey, timeout,
                               extra_bindings: dict | None = None):
    """Open the v2 portal shortcut editor.

    If *backend* is None, a fresh PortalBackend is created and started
    (with BindShortcuts) for the editor session.

    This call blocks until the user closes the portal editor dialog.
    """
    if backend is None:
        backend = PortalBackend(
            hotkey=current_hotkey or "",
            extra_bindings=extra_bindings or {},
            portal_version=2,
            auto_sync=False,
            quiet=True,
        )
        await backend.start(bus)
        if getattr(backend, "_bind_rejected", False):
            log.info("Bind was rejected — skipping editor.")
            return None
    print(
        "\n  Using GlobalShortcuts portal v2 for hotkey configuration.\n"
        "  The desktop's shortcut editor should open shortly.\n"
        "  Configure your desired hotkeys in the portal and apply them."
    )
    log.info("Opening portal shortcut configuration dialog (v2 ConfigureShortcuts)")
    try:
        print("  Shortcut editor opened.")
        dialog_handled = await backend.configure_shortcuts()
        if not dialog_handled:
            print(f"  Close the editor and press Enter to continue (or wait {timeout:.0f}s)...")
            try:
                await asyncio.wait_for(
                    asyncio.get_event_loop().run_in_executor(None, input),
                    timeout=timeout,
                )
            except asyncio.TimeoutError:
                print(f"  Timed out after {timeout:.0f}s.")
                return None
        print("  Reading shortcuts back...")
        await asyncio.sleep(0.5)
        # Use a fresh discovery session to read the current portal state,
        # since the editor session may hold stale data on KDE.
        reader = PortalBackend(hotkey="", extra_bindings={},
                               portal_version=2, auto_sync=False, quiet=True)
        await reader.start(bus, bind_shortcuts=False)
        result_shortcuts = await reader.list_shortcuts()
        await reader.stop()

        # ── Read back main hotkey ──
        result_main_stt = None
        for sid, props in result_shortcuts:
            if sid == _SHORTCUT_ID:
                trigger = props.get("trigger") or props.get("preferred_trigger", "")
                if not trigger:
                    trigger = props.get("trigger_description", "")
                result_main_stt = _portal_accel_to_stt(trigger)
                if result_main_stt:
                    log.info("ConfigureShortcuts: user chose %s", result_main_stt)
                else:
                    log.warning("ConfigureShortcuts: could not parse portal trigger %r", trigger)
                break

        # ── Verification pass: check extra bindings ──
        portal_ids = {sid for sid, _ in result_shortcuts}
        for action_id, expected_hotkey in (extra_bindings or {}).items():
            pname = _portal_action(action_id)
            if not pname:
                continue
            if pname not in portal_ids:
                log.warning("ConfigureShortcuts: expected shortcut %s (%s) not found in portal",
                            pname, expected_hotkey)
                print(f"  Warning: shortcut '{pname}' ({expected_hotkey}) was not registered"
                      f" — another application may be using this key.")
            else:
                for sid, props in result_shortcuts:
                    if sid == pname:
                        desc = props.get("trigger_description", "")
                        if not desc:
                            log.warning("ConfigureShortcuts: shortcut %s has no trigger (conflict?)",
                                        pname)
                            print(f"  Warning: shortcut '{pname}' ({expected_hotkey})"
                                  f" appears to be disabled (key conflict).")
                        break

        if result_main_stt:
            return result_main_stt
        log.warning("Could not read new main hotkey from portal response")
        return None
    except asyncio.TimeoutError:
        print(f"  Editor closed due to timeout ({timeout:.0f}s).")
        return None
    except (PortalError, Exception) as exc:
        log.warning("ConfigureShortcuts failed: %s", exc)
        return None


_PORTAL_TO_STT_MOD = {
    "CTRL": "ctrl", "CONTROL": "ctrl",
    "SHIFT": "shift",
    "ALT": "alt",
    "SUPER": "cmd", "META": "cmd", "WIN": "cmd",
}
_PORTAL_TO_STT_KEY = {
    "SPACE": "space", "RETURN": "enter", "TAB": "tab",
    "ESCAPE": "esc", "BACKSPACE": "backspace", "DELETE": "delete",
    "HOME": "home", "END": "end", "INSERT": "insert",
    "PAGEUP": "page_up", "PAGEDOWN": "page_down",
    "LEFT": "left", "RIGHT": "right", "UP": "up", "DOWN": "down",
    "GRAVE": "`",
}


def _portal_accel_to_stt(accel: str) -> str | None:
    """Convert a portal accelerator like ``CTRL+SHIFT+SPACE`` to
    STT-Flow format ``<ctrl>+<shift>+space``."""
    if not accel:
        return None
    parts = accel.strip().upper().split("+")
    mods, key = parts[:-1], parts[-1]
    stt_parts = []
    for m in mods:
        canon = _PORTAL_TO_STT_MOD.get(m)
        if not canon:
            return None
        stt_parts.append(f"<{canon}>")
    mapped = _PORTAL_TO_STT_KEY.get(key)
    if mapped:
        stt_parts.append(mapped)
    elif len(key) == 1 and key.isalnum():
        stt_parts.append(key.lower())
    elif key.startswith("F") and len(key) <= 3 and key[1:].isdigit():
        stt_parts.append(key.lower())
    elif len(key) == 1 and key.isprintable():
        stt_parts.append(key)
    else:
        return None
    return "+".join(stt_parts)


async def _configure_shortcuts(bus, timeout: float) -> str | None:
    """Use portal v2 ConfigureShortcuts to let the user pick a shortcut.

    Creates a temporary session, binds a placeholder, opens the desktop's
    shortcut editor, waits for the user to configure it, reads back the
    result, and returns the chosen shortcut in STT-Flow format
    (e.g. ``<ctrl>+<shift>+space``).
    """
    from dbus_fast import Message, MessageType
    import uuid

    log.info("Opening portal shortcut configuration dialog (v2 ConfigureShortcuts)")

    # Build a backend with a placeholder hotkey.
    # auto_sync=False: this is a temporary backend for the editor dialog;
    # reconciliation is not needed here (the editor will let the user pick).
    backend = PortalBackend(
        hotkey="CTRL+SHIFT+SPACE",
        extra_bindings={},
        portal_version=2,
        auto_sync=False,
        quiet=True,
    )

    try:
        await backend.start(bus)
    except Exception as exc:
        log.warning("ConfigureShortcuts: backend start failed: %s", exc)
        return None

    try:
        # Open the desktop's shortcut editor.
        await backend.configure_shortcuts()
        log.info("ConfigureShortcuts: dialog opened, waiting for user changes...")

        # Wait for the user to finish configuring.
        changed = await backend.wait_shortcuts_changed(timeout=timeout)
        if not changed:
            log.info("ConfigureShortcuts: timeout waiting for user changes")
            return None

        # Give the portal a moment to settle, then read back.
        await asyncio.sleep(0.5)
        shortcuts = await backend.list_shortcuts()
        log.info("ConfigureShortcuts: read %d shortcuts back", len(shortcuts))

        # Find the main dictation shortcut and extract its trigger.
        for sid, props in shortcuts:
            if sid == _SHORTCUT_ID:
                trigger = props.get("trigger") or props.get("preferred_trigger", "")
                stt = _portal_accel_to_stt(trigger)
                if stt:
                    log.info("ConfigureShortcuts: user chose %s  (portal: %s)", stt, trigger)
                    return stt
                else:
                    log.warning("ConfigureShortcuts: could not parse portal trigger %r", trigger)
                    return trigger  # return raw as fallback

        log.warning("ConfigureShortcuts: no shortcut found for id %s", _SHORTCUT_ID)
        return None
    finally:
        try:
            await backend.stop()
        except Exception:
            log.debug("ConfigureShortcuts: backend stop failed", exc_info=True)


async def _prompt_typed(bus, timeout: float) -> str | None:
    """Prompt the user to type a shortcut string and submit as preference."""
    print("Enter your desired hotkey (e.g., Ctrl+Shift+Space):")
    try:
        import select
        if sys.stdin in select.select([sys.stdin], [], [], timeout)[0]:
            raw = sys.stdin.readline().strip()
            if raw:
                parsed = _parse_typed_hotkey(raw)
                if parsed:
                    return parsed
                print(f"Could not parse '{raw}'. Try again.")
    except Exception:
        pass
    return None


_capture_active = False


_capture_active = False


def _capture_terminal(timeout: float = 10) -> str | None:
    """Interactive terminal-based key capture.

    Reads key events from stdin using raw terminal mode.  Falls back
    to typed input for unrecognized sequences.
    """
    import select
    import termios
    import traceback
    import tty

    global _capture_active
    if _capture_active:
        log.debug("Terminal capture: re-entered! Stack:\n%s",
                   "".join(traceback.format_stack()))
        return None
    _capture_active = True
    held_mods = set()
    main_key = None
    deadline = time.monotonic() + timeout

    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        log.debug("Terminal capture: raw mode enabled, fd=%d", fd)
        sys.stdout.write(
            "\rPress your desired hotkey combination (10s timeout)...\r\n"
            "\rCtrl+C to cancel.\r\n"
        )
        sys.stdout.flush()

        while time.monotonic() < deadline:
            if not select.select([sys.stdin], [], [], 0.05)[0]:
                continue

            ch = sys.stdin.buffer.read(1)
            if not ch:
                log.debug("Terminal capture: read returned empty")
                break
            b = ch[0]
            log.debug("Terminal capture: received byte 0x%02x (%d)", b, b)

            if b == 0x03:
                log.debug("Terminal capture: Ctrl+C")
                print("\nExiting.")
                sys.exit(0)

            # Escape sequences: CSI (ESC [ / ESC O) and Alt (ESC char)
            if b == 0x1B:
                more = sys.stdin.buffer.read(1)
                if not more:
                    log.debug("Terminal capture: bare escape")
                    continue
                next_b = more[0]
                # CSI sequence: ESC [ or ESC O
                if next_b in (0x5B, 0x4F):  # '[' or 'O'
                    # Read the rest of the CSI sequence up to final byte (0x40-0x7E).
                    csi = ch + more
                    while True:
                        cb = sys.stdin.buffer.read(1)
                        if not cb:
                            break
                        csi += cb
                        if 0x40 <= cb[0] <= 0x7E:
                            break
                    log.debug("Terminal capture: CSI sequence %s", csi.hex())
                    last = csi[-1]
                    CSI = {0x41: "up", 0x42: "down", 0x43: "right",
                           0x44: "left", 0x48: "home", 0x46: "end"}
                    if last in CSI:
                        main_key = CSI[last]
                        log.debug("Terminal capture: special key %s", main_key)
                        break
                    elif last == 0x7E:
                        main_key = "insert"
                        log.debug("Terminal capture: insert key")
                        break
                    elif len(csi) >= 4 and csi[2:4] == b"5~":
                        main_key = "page_up"
                        break
                    elif len(csi) >= 4 and csi[2:4] == b"6~":
                        main_key = "page_down"
                        break
                    else:
                        # Unrecognized CSI sequence — fall back to typed input.
                        log.debug("Terminal capture: unrecognized CSI %s", csi.hex())
                        sys.stdout.write(
                            "\rCould not decode that key combination."
                            " Switching to manual entry.\r\n")
                        sys.stdout.flush()
                        main_key = None
                        break
                # Alt/Meta + key: ESC followed by a character.
                held_mods.add("alt")
                if 0x41 <= next_b <= 0x5A:
                    held_mods.add("shift")
                    main_key = chr(next_b).lower()
                elif 0x61 <= next_b <= 0x7A:
                    main_key = chr(next_b)
                elif 0x20 <= next_b <= 0x7E:
                    main_key = chr(next_b)
                elif 0x01 <= next_b <= 0x1A:
                    held_mods.add("ctrl")
                    main_key = chr(0x60 + next_b)
                else:
                    log.debug("Terminal capture: Alt+unhandled byte 0x%02x", next_b)
                    continue
                log.debug("Terminal capture: Alt+%s", main_key)
                break

            else:
                # Read the key and wait briefly for any trailing bytes
                # (e.g. Alt sends ESC then the key, which may arrive in
                # separate reads at low baud rates).
                def _wait_and_read_more(delay=0.01):
                    more_bytes = b""
                    while True:
                        r, _, _ = select.select([sys.stdin], [], [], delay)
                        if not r:
                            break
                        piece = sys.stdin.buffer.read(1)
                        if not piece:
                            break
                        more_bytes += piece
                        delay = 0.003  # shorter wait after first trailing byte
                    return more_bytes

                # Uppercase letter = Shift held
                if 0x41 <= b <= 0x5A:
                    held_mods.add("shift")
                    main_key = chr(b).lower()
                    log.debug("Terminal capture: Shift+%s (byte 0x%02x)", main_key, b)
                # Lowercase letter
                elif 0x61 <= b <= 0x7A:
                    main_key = chr(b)
                    log.debug("Terminal capture: %s (byte 0x%02x)", main_key, b)
                # Other printable
                elif 0x20 <= b <= 0x7E:
                    main_key = chr(b)
                    log.debug("Terminal capture: printable '%s' (byte 0x%02x)", main_key, b)
                # Ctrl+letter
                elif 0x01 <= b <= 0x1A:
                    held_mods.add("ctrl")
                    main_key = chr(0x60 + b)
                    log.debug("Terminal capture: Ctrl+%s (byte 0x%02x)", main_key, b)
                    # Ctrl+letter is always a single byte; no collection needed.
                    break
                # Backspace / Tab / Enter
                elif b == 0x7F:
                    main_key = "backspace"
                    log.debug("Terminal capture: backspace")
                elif b == 0x09:
                    main_key = "tab"
                    log.debug("Terminal capture: tab")
                elif b == 0x0D:
                    main_key = "enter"
                    log.debug("Terminal capture: enter")
                else:
                    log.debug("Terminal capture: unhandled byte 0x%02x", b)
                    continue

                # Brief window for trailing bytes that belong to this chord.
                tail = _wait_and_read_more()
                if tail:
                    log.debug("Terminal capture: trailing bytes %s", tail.hex())
                    # If the first trailing byte could be an Alt prefix,
                    # treat the whole thing as Alt+key.
                    if tail[0] == 0x1B or (main_key and tail[0] in (0x61, 0x41)):
                        held_mods.add("alt")
                        if main_key:
                            log.debug("Terminal capture: interpreted as Alt+%s", main_key)
                    else:
                        log.debug("Terminal capture: unexpected trailing bytes, ignoring")
                break

    except Exception as exc:
        log.debug("Terminal capture: exception %s", exc)
        _capture_active = False
        return None
    finally:
        try:
            termios.tcsetattr(fd, termios.TCSANOW, old)
        except Exception:
            pass
        sys.stdout.write("\r\n")
        sys.stdout.flush()

    _capture_active = False
    if main_key is None:
        log.debug("Terminal capture: no key detected, falling back to typed input")
        return _fallback_typed(timeout)

    parts = [f"<{m}>" for m in sorted(held_mods)]
    parts.append(main_key)
    result = "+".join(parts)
    log.debug("Terminal capture: result = %s", result)
    return result


class _DbusOnlyBackend:
    """Backend that only starts the DBusControlService.

    No automatic shortcut registration — the user registers shortcuts
    manually in their desktop environment's settings, pointing them at
    ``gdbus call --session --dest org.sttflow ...`` commands.
    """

    def __init__(self, on_shortcut=None, hotkey=None, extra_bindings=None,
                 on_action=None, toggle_mode=True):
        self._on_shortcut = on_shortcut
        self._on_action = on_action
        self._hotkey = hotkey
        self._extra_bindings = extra_bindings or {}
        self._control = DBusControlService(on_shortcut=on_shortcut,
                                           on_action=on_action)
        self._ready = False
        self._caps = {"press": False, "release": False, "repeatable": False}

    @property
    def ready(self):
        return self._ready

    @property
    def capabilities(self):
        return self._caps

    async def start(self, bus):
        """Start D-Bus service and print manual registration instructions."""
        await self._control.start(bus)
        try:
            from .. import config as _cfg_mod
            _cfg = _cfg_mod.load()
            caps_str = _cfg.get("dbus_only_caps", "press,repeatable")
            self._caps = {
                "press": "press" in caps_str,
                "release": "release" in caps_str,
                "repeatable": "repeatable" in caps_str,
            }
            self._caps["dbus_only_repeat_delay"] = _cfg.get("dbus_only_repeat_delay_ms", 500)
            self._caps["dbus_only_repeat_interval"] = _cfg.get("dbus_only_repeat_interval_ms", 30)
        except Exception:
            pass
        self._ready = True
        print(
            "\n  D-Bus control service is running — no shortcuts were registered"
            " automatically.\n"
            "  The following D-Bus commands are available.  Register them manually"
            " in your\n"
            "  desktop environment's shortcut settings.\n"
        )
        _print_dbus_help()
        _print_caps_help(self._caps)

    async def stop(self):
        await self._control.stop()
        self._ready = False


def _print_dbus_help():
    """Print a table of available D-Bus commands for manual registration."""
    methods = [
        ("Toggle", "Start/stop recording (toggle mode)"),
        ("Activate", "Start recording (PTT press)"),
        ("Deactivate", "Stop recording (PTT release)"),
        ("Pause", "Pause/resume the hotkey listener"),
        ("PauseRecording", "Pause/resume an active recording"),
        ("ToggleMode", "Switch between PTT and toggle mode"),
        ("CyclePromptLeft", "Previous LLM prompt"),
        ("CyclePromptRight", "Next LLM prompt"),
        ("ToggleLLM", "Toggle LLM post-processing"),
        ("ReloadPrompts", "Reload prompts from disk"),
    ]
    for name, desc in methods:
        print(f"    org.sttflow.Control.{name:20s}  {desc}")
    print()
    print("  Example gdbus command for a shortcut:")
    print('    gdbus call --session --dest org.sttflow \\')
    print('      --object-path /org/sttflow/Control \\')
    print('      --method org.sttflow.Control.Toggle')
    print()


def _print_caps_help(caps: dict | None = None):
    if caps:
        print(f"  Current capabilities: press={caps.get('press')} release={caps.get('release')} repeatable={caps.get('repeatable')}")
        if caps.get("repeatable"):
            print(f"  Repeat delay: {caps.get('dbus_only_repeat_delay')}ms  interval: {caps.get('dbus_only_repeat_interval')}ms")
    print(
        "  Configure via ``dbus_only_caps`` (comma-separated): press, release, repeatable\n"
        "  Repeat timing: ``dbus_only_repeat_delay_ms`` and ``dbus_only_repeat_interval_ms``\n"
    )
