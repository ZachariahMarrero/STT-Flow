"""GlobalShortcuts portal backend for Wayland.

Requires dbus-fast (drop-in replacement for dbus-next).  Uses org.freedesktop.portal.GlobalShortcuts over
the session D-Bus to register shortcuts and receive activation signals.
"""

import asyncio
import logging
import os
import re
import sys
import uuid

from ..keys import Key

log = logging.getLogger(__name__)

_PORTAL_BUS_NAME = "org.freedesktop.portal.Desktop"
_PORTAL_PATH = "/org/freedesktop/portal/desktop"
_PORTAL_IFACE = "org.freedesktop.portal.GlobalShortcuts"
_REQUEST_IFACE = "org.freedesktop.portal.Request"
_SESSION_IFACE = "org.freedesktop.portal.Session"
_SHORTCUT_ID = "stt-flow-dictate"


def _detect_desktop_environment() -> str | None:
    """Return ``"kde"``, ``"gnome"``, or ``None`` based on env vars."""
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
    session = os.environ.get("DESKTOP_SESSION", "").lower()
    if "kde" in desktop or "plasma" in session:
        return "kde"
    if "gnome" in desktop or "gnome" in session:
        return "gnome"
    return None


def ensure_desktop_entry(app_id: str) -> None:
    """Create a .desktop file for the portal to identify our application.

    Required by GNOME's portal implementation — it rejects BindShortcuts
    when the caller has no valid app_id.  Harmless on KDE.
    *app_id* should match the value passed to ``Register``.
    """
    from pathlib import Path
    data_home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    desktop_dir = data_home / "applications"
    desktop_dir.mkdir(parents=True, exist_ok=True)
    desktop_file = desktop_dir / f"{app_id}.desktop"
    if not desktop_file.exists():
        desktop_file.write_text(
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=STT-Flow\n"
            f"Exec={sys.argv[0] if sys.argv and sys.argv[0] else '/usr/bin/true'}\n"
            "NoDisplay=true\n",
            encoding="utf-8",
        )
        log.info("Created portal desktop entry: %s", desktop_file)

_MODIFIERS = {
    "ctrl": "CTRL", "control": "CTRL", "shift": "SHIFT",
    "alt": "ALT", "super": "SUPER", "win": "SUPER", "meta": "SUPER",
}
_KEYS = {
    "space": "SPACE", "enter": "RETURN", "return": "RETURN",
    "tab": "TAB", "esc": "ESCAPE", "escape": "ESCAPE",
    "backspace": "BACKSPACE", "delete": "DELETE",
    "home": "HOME", "end": "END", "insert": "INSERT",
    "page_up": "PAGEUP", "page_down": "PAGEDOWN",
    "left": "LEFT", "right": "RIGHT", "up": "UP", "down": "DOWN",
    "`": "GRAVE", "grave": "GRAVE",
    "caps_lock": "CAPSLOCK", "print_screen": "PRINTSCREEN",
    "scroll_lock": "SCROLLLOCK", "pause": "PAUSE",
    "semicolon": "SEMICOLON", ";": "SEMICOLON",
    "apostrophe": "APOSTROPHE", "'": "APOSTROPHE",
    "comma": "COMMA", ",": "COMMA",
    "period": "PERIOD", ".": "PERIOD",
    "slash": "SLASH", "/": "SLASH",
    "backslash": "BACKSLASH", "\\": "BACKSLASH",
    "minus": "MINUS", "-": "MINUS",
    "equal": "EQUAL", "=": "EQUAL",
    "bracketleft": "BRACKETLEFT", "[": "BRACKETLEFT",
    "bracketright": "BRACKETRIGHT", "]": "BRACKETRIGHT",
    "asterisk": "ASTERISK", "*": "ASTERISK",
    "kp_multiply": "KP_MULTIPLY", "kp_*": "KP_MULTIPLY",
    "kp_add": "KP_ADD", "kp_+": "KP_ADD",
    "kp_subtract": "KP_SUBTRACT", "kp_-": "KP_SUBTRACT",
    "kp_divide": "KP_DIVIDE", "kp_/": "KP_DIVIDE",
    "kp_enter": "KP_ENTER",
    "kp_decimal": "KP_DECIMAL", "kp_.": "KP_DECIMAL",
    "kp_0": "KP_0", "kp_1": "KP_1", "kp_2": "KP_2",
    "kp_3": "KP_3", "kp_4": "KP_4", "kp_5": "KP_5",
    "kp_6": "KP_6", "kp_7": "KP_7", "kp_8": "KP_8", "kp_9": "KP_9",
}

# Build a canonical name table from _KEYS.
# Maps any known form (STT-Flow key, portal accelerator, display name)
# to the lowercased STT-Flow key name for comparison.
_KEY_CANONICAL: dict[str, str] = {}
for stt_name, portal_name in _KEYS.items():
    _KEY_CANONICAL.setdefault(stt_name.lower(), stt_name.lower())
    _KEY_CANONICAL.setdefault(portal_name.lower(), stt_name.lower())

# GNOME requires canonical xkbcommon key names (Title Case, PascalCase,
# or lowercase depending on the key), not UPPERCASE from _KEYS.
_GNOME_KEY_NAMES: dict[str, str] = {
    "GRAVE": "grave",
    "SPACE": "space",
    "RETURN": "Return",
    "TAB": "Tab",
    "ESCAPE": "Escape",
    "BACKSPACE": "BackSpace",
    "DELETE": "Delete",
    "HOME": "Home",
    "END": "End",
    "INSERT": "Insert",
    "PAGEUP": "Page_Up",
    "PAGEDOWN": "Page_Down",
    "LEFT": "Left",
    "RIGHT": "Right",
    "UP": "Up",
    "DOWN": "Down",
    "CAPSLOCK": "Caps_Lock",
    "PRINTSCREEN": "Print",
    "SCROLLLOCK": "Scroll_Lock",
    "PAUSE": "Pause",
    "SEMICOLON": "semicolon",
    "APOSTROPHE": "apostrophe",
    "COMMA": "comma",
    "PERIOD": "period",
    "SLASH": "slash",
    "BACKSLASH": "backslash",
    "MINUS": "minus",
    "EQUAL": "equal",
    "BRACKETLEFT": "bracketleft",
    "BRACKETRIGHT": "bracketright",
    "ASTERISK": "asterisk",
    "KP_MULTIPLY": "KP_Multiply",
    "KP_ADD": "KP_Add",
    "KP_SUBTRACT": "KP_Subtract",
    "KP_DIVIDE": "KP_Divide",
    "KP_ENTER": "KP_Enter",
    "KP_DECIMAL": "KP_Decimal",
    "KP_0": "KP_0", "KP_1": "KP_1", "KP_2": "KP_2",
    "KP_3": "KP_3", "KP_4": "KP_4", "KP_5": "KP_5",
    "KP_6": "KP_6", "KP_7": "KP_7", "KP_8": "KP_8", "KP_9": "KP_9",
}
# Add modifier aliases (different DEs use different names).
_MOD_CANONICAL = {
    "ctrl": "ctrl", "control": "ctrl",
    "shift": "shift",
    "alt": "alt", "option": "alt",
    "super": "super", "meta": "super", "win": "super", "logo": "super",
    "cmd": "cmd", "command": "cmd",
}
_KEY_CANONICAL.update(_MOD_CANONICAL)

class PortalError(RuntimeError):
    pass


def _strip_tags(raw: str) -> str:
    """Remove trailing metadata tags like '[wayland]' or '[display:…]'."""
    while " [" in raw and raw.endswith("]"):
        raw, _, _ = raw.rpartition(" [")
        raw = raw.rstrip()
    return raw


def portal_shortcut_from_hotkey(hotkey_str: str | None) -> str:
    """Translate an STT-Flow hotkey string to a portal accelerator string."""
    if hotkey_str is None:
        return "CTRL+SHIFT+SPACE"
    hotkey_str = _strip_tags(hotkey_str)
    parts = [p.strip().lower() for p in hotkey_str.split("+")]
    if not parts or any(not p for p in parts):
        raise ValueError(f"Invalid hotkey: {hotkey_str!r}")
    parts = [p[1:-1] if p.startswith("<") and p.endswith(">") else p
             for p in parts]

    modifiers, key = parts[:-1], parts[-1]
    if not modifiers or any(m not in _MODIFIERS for m in modifiers):
        if modifiers:
            raise ValueError(f"Not a single accelerator chord: {hotkey_str!r}")

    if key in _KEYS:
        key = _KEYS[key]
    elif re.fullmatch(r"[a-z0-9]", key) or re.fullmatch(r"f(?:[1-9]|1[0-9]|2[0-4])", key):
        key = key.upper()
    elif len(key) == 1 and key.isprintable():
        pass  # single printable char like ; [ ] passes through
    else:
        raise ValueError(f"Unsupported Wayland portal hotkey: {hotkey_str!r}")

    mapped_modifiers = [_MODIFIERS[m] for m in modifiers]
    if len(set(mapped_modifiers)) != len(mapped_modifiers):
        raise ValueError(f"Repeated modifiers in {hotkey_str!r}")
    return "+".join([*mapped_modifiers, key])


_ACTION_ID_MAP = {
    "stt_flow_pause": "stt-flow-pause",
    "stt_flow_toggle_mode": "stt-flow-toggle-mode",
    "stt_flow_llm_prompt_switch_left": "stt-flow-prompt-left",
    "stt_flow_llm_prompt_switch_right": "stt-flow-prompt-right",
    "stt_flow_toggle_llm": "stt-flow-toggle-llm",
    "stt_flow_reload_llm_prompts": "stt-flow-reload-prompts",
    "stt_flow_pause_recording": "stt-flow-pause-rec",
}


def _portal_action(action_id: str) -> str | None:
    """Map an STT-Flow action ID to its portal action name."""
    return _ACTION_ID_MAP.get(action_id)


class PortalBackend:
    """Manages a GlobalShortcuts portal session.

    Connects to the session D-Bus, creates a portal session, binds
    shortcuts, and delivers Activated/Deactivated signals through
    the *on_shortcut* callback (for the main hotkey) or the
    *on_action* callback (for extra bindings like F6-F11, pause).

    Portal v2+ methods (ConfigureShortcuts, ListShortcuts) are
    available when *portal_version* >= 2.
    """

    def __init__(self, on_shortcut=None, hotkey=None, extra_bindings=None,
                 on_action=None, portal_version=1, auto_sync=True,
                 desktop_env: str | None = None,
                 app_id: str = "org.sttflow.STTFlow",
                 exit_on_fail: bool = False,
                 trigger_template: str = "",
                 trigger_placeholder: str = "{key}",
                 strict_matching: bool = False,
                 reconfigure_delay: float = 0.5,
                 auto_reconfigure: bool = True,
                 quiet: bool = False):
        self._on_shortcut = on_shortcut
        self._on_action = on_action
        self._hotkey = hotkey
        self._extra_bindings = extra_bindings or {}
        self._portal_version = portal_version
        self._auto_sync = auto_sync
        self._auto_reconfigure = auto_reconfigure
        self._desktop_env = desktop_env or _detect_desktop_environment()
        self._app_id = app_id
        self._exit_on_fail = exit_on_fail
        self._reconfigure_delay = reconfigure_delay
        self._quiet = quiet
        self._bind_rejected = False
        self._strict_matching = strict_matching
        self._trigger_placeholder = trigger_placeholder
        # Determine the trigger template: explicit config, auto-detect, or
        # fall back to the bare ``{key}`` format (KDE‑style).
        # ``_template_explicit`` tracks whether the user set it in config
        # — if so, extraction failure means no match (skip fallback).
        self._template_explicit = bool(trigger_template)
        # Parse trigger_template: a plain string or a JSON array of strings.
        import json as _json
        if trigger_template:
            try:
                parsed = _json.loads(trigger_template)
                if isinstance(parsed, list):
                    self._trigger_templates = [str(t) for t in parsed]
                else:
                    self._trigger_templates = [trigger_template]
            except (_json.JSONDecodeError, TypeError):
                self._trigger_templates = [trigger_template]
        elif self._desktop_env == "gnome":
            self._trigger_templates = ["Press {key}"]
        else:
            self._trigger_templates = ["{key}"]
        self._trigger_template = self._trigger_templates[0]  # primary for display
        log.debug("PortalBackend templates=%s strict=%s auto_sync=%s exit_on_fail=%s",
                  self._trigger_templates, self._strict_matching, self._auto_sync, self._exit_on_fail)
        self._bus = None
        self._session = None
        self._held = False
        self._pending = {}
        self._early = {}
        self._ready = False
        self._error = None
        # id -> gdbus method name for extra actions
        self._portal_shortcuts: dict[str, str] = {}
        self._shortcuts_changed = asyncio.Event()

    @property
    def ready(self):
        return self._ready

    @property
    def error(self):
        return self._error

    @staticmethod
    def _portal_trigger_for_hotkey(stt_hotkey: str) -> str:
        """Convert an STT-Flow hotkey to portal accelerator string.

        Like ``portal_shortcut_from_hotkey()`` but maps key names to
        the canonical xkbcommon form (``Return``, ``Page_Up``, ``grave``)
        that GNOME's portal requires.
        """
        accel = portal_shortcut_from_hotkey(stt_hotkey)
        accel_parts = accel.split("+")
        key_part = accel_parts[-1]
        if key_part in _GNOME_KEY_NAMES:
            accel_parts[-1] = _GNOME_KEY_NAMES[key_part]
        return "+".join(accel_parts)

    def _build_shortcut_list(self, hotkey, extra_bindings):
        """Build the ``a(sa{sv})`` shortcut list for ``BindShortcuts``.

        Returns a list of ``[shortcut_id, {props_dict}]`` entries (with
        Variant-wrapped values), ready to pass to the portal.  Also
        populates ``self._portal_shortcuts`` (portal-name → action-id).
        """
        shortcuts = []

        # Main dictation hotkey (skipped when empty — e.g. during pause).
        if hotkey:
            preferred = self._portal_trigger_for_hotkey(hotkey)
            shortcuts.append([_SHORTCUT_ID, {
                "description": self._variant("s", "STT-Flow push-to-talk"),
                "preferred_trigger": self._variant("s", preferred),
            }])

        # Extra bindings (F6-F11, pause, etc.).
        for action_id, hotkey_str in extra_bindings.items():
            pname = _portal_action(action_id)
            if not pname:
                continue
            try:
                accel = self._portal_trigger_for_hotkey(hotkey_str)
            except ValueError:
                log.debug("Skipping portal shortcut %s: invalid hotkey %s", action_id, hotkey_str)
                continue
            shortcuts.append([pname, {
                "description": self._variant("s", f"STT-Flow {action_id}"),
                "preferred_trigger": self._variant("s", accel),
            }])
            self._portal_shortcuts[pname] = action_id

        return shortcuts

    async def start(self, bus, stop_event=None, bind_shortcuts=True):
        """Open a portal session and optionally bind configured shortcuts.

        *bus* is a connected dbus_fast.aio.MessageBus.
        *stop_event* is an asyncio.Event that, when set, cancels
          pending portal request waits during shutdown.
        *bind_shortcuts*: when True (default), calls BindShortcuts after
          creating the session.  Set to False for a discovery-only session
          where ListShortcuts will be used to read persisted shortcuts.
        Returns when registration completes (or fails).
        """
        self._bus = bus
        self._stop_event = stop_event or asyncio.Event()
        self._bus.add_message_handler(self._on_message)
        self._held = False
        self._pending.clear()
        self._early.clear()
        self._portal_shortcuts.clear()

        await self._add_match(bus,
            "type='signal',interface='org.freedesktop.portal.Request',"
            "member='Response',path_namespace='/org/freedesktop/portal/desktop/request'")
        await self._add_match(bus,
            "type='signal',interface='org.freedesktop.portal.GlobalShortcuts',"
            "path='/org/freedesktop/portal/desktop'")

        # Register ourselves with the portal so the desktop knows our
        # application identity (required by GNOME, harmless on KDE).
        try:
            from dbus_fast import Message, MessageType
            reg_reply = await bus.call(Message(
                destination="org.freedesktop.portal.Desktop",
                path="/org/freedesktop/portal/desktop",
                interface="org.freedesktop.host.portal.Registry",
                member="Register",
                signature="sa{sv}",
                body=[self._app_id, {}],
            ))
            if reg_reply.message_type == MessageType.ERROR:
                err_body = str(reg_reply.body)
                if "already associated" in err_body:
                    log.debug("Portal app already registered (auto-resolved)")
                else:
                    log.debug("Portal app registration failed: %s | %s",
                              reg_reply.error_name, reg_reply.body)
        except Exception as exc:
            log.debug("Portal app registration failed: %s", exc)

        create_result = await self._portal_request(
            bus, "CreateSession", "a{sv}",
            [{"session_handle_token":
              self._variant("s", "s" + uuid.uuid4().hex)}],
        )
        self._session = create_result["session_handle"].value

        if not bind_shortcuts:
            # Discovery-only session: skip binding, just mark ready.
            self._ready = True
            return

        shortcuts = self._build_shortcut_list(self._hotkey, self._extra_bindings)

        try:
            bind_result = await self._portal_request(
                bus, "BindShortcuts", "oa(sa{sv})sa{sv}",
                [self._session, shortcuts, "", {}],
            )
        except PortalError as exc:
            err = str(exc)
            # GNOME may return code 2 even when bind succeeded (no dialog).
            if "response=2" in err:
                log.debug("BindShortcuts code=2 — treating as success (GNOME behaviour)")
                bind_result = {}
            elif "response=1" in err:
                # User rejected the bind dialog — run with no shortcuts.
                log.warning("BindShortcuts rejected by user — continuing without shortcuts")
                self._bind_rejected = True
                bind_result = {}
            else:
                raise
        assigned = bind_result.get("shortcuts")
        # Only verify the main shortcut was returned if we actually sent it.
        had_main = bool(self._hotkey)
        if assigned is not None and had_main and not any(
                item[0] == _SHORTCUT_ID for item in assigned.value):
            raise PortalError("Portal did not return the STT-Flow shortcut")
        self._ready = True
        if not self._quiet:
            log.info("Portal shortcuts bound (%d total)", len(shortcuts))

        if self._auto_sync:
            await self._verify_and_sync()

    async def stop(self):
        """Close the portal session and clean up."""
        self._emit(False)
        if self._session and self._bus:
            from dbus_fast import Message
            try:
                await asyncio.wait_for(self._bus.call(Message(
                    destination=_PORTAL_BUS_NAME, path=self._session,
                    interface=_SESSION_IFACE, member="Close",
                )), timeout=2)
            except Exception:
                log.debug("Portal session close failed", exc_info=True)
        self._session = None
        self._ready = False

    async def _session_list_shortcuts(self, session_handle: str):
        """Like ``list_shortcuts()`` but works on an arbitrary session handle.

        Used internally by ``reconfigure_v1()`` to inspect a session before
        closing it.  Requires an active bus connection.

        .. note::
           ``ListShortcuts`` uses the async request/response signal pattern
           (same as ``CreateSession`` / ``BindShortcuts``), NOT a direct
           D-Bus reply.  We must go through ``_portal_request`` to wait for
           the ``Response`` signal.
        """
        result = await self._portal_request(
            self._bus, "ListShortcuts", "oa{sv}",
            [session_handle, {}],
        )
        shortcuts = result.get("shortcuts")
        if shortcuts is None:
            log.debug("_session_list_shortcuts: no 'shortcuts' key in response")
            return []
        out = []
        for item in shortcuts.value:
            sid = item[0]
            props = {}
            for k, v in item[1].items():
                props[k] = v.value
            out.append((sid, props))
        log.debug("_session_list_shortcuts: %d shortcut(s) for session %s",
                  len(out), session_handle)
        return out

    async def _bind_and_close(self, shortcuts):
        """Create a temporary session, bind *shortcuts*, close it.

        Returns None.  Used internally by ``reconfigure_v1()`` for the
        intermediate removal step.
        """
        log.debug("_bind_and_close: binding %d shortcut(s) in temp session",
                  len(shortcuts))
        create_result = await self._portal_request(
            self._bus, "CreateSession", "a{sv}",
            [{"session_handle_token":
              self._variant("s", "s" + uuid.uuid4().hex)}],
        )
        temp_session = create_result["session_handle"].value
        try:
            try:
                await self._portal_request(
                    self._bus, "BindShortcuts", "oa(sa{sv})sa{sv}",
                    [temp_session, shortcuts, "", {}],
                )
            except PortalError as exc:
                if "response=2" in str(exc):
                    log.debug("_bind_and_close: BindShortcuts code=2 — treating as success")
                else:
                    raise
        finally:
            from dbus_fast import Message
            try:
                await asyncio.wait_for(self._bus.call(Message(
                    destination=_PORTAL_BUS_NAME, path=temp_session,
                    interface=_SESSION_IFACE, member="Close",
                )), timeout=2)
            except Exception:
                log.debug("_bind_and_close: close failed", exc_info=True)

    async def reconfigure_v1(self, new_hotkey, new_extra_bindings,
                              reconfigure_delay: float | None = None):
        """Update registered shortcuts using the two-session workaround.

        This is the portal v1 method for programmatically updating
        shortcuts when the user explicitly changes their hotkey
        configuration inside STT-Flow.  It works around KDE's
        persistence model where ``preferred_trigger`` changes for an
        existing shortcut ID are ignored.

        Procedure:
          1. Read existing shortcuts via ``ListShortcuts``.
          2. Build the desired shortcut set.
          3. If nothing changed, return early.
          4. Close the current portal session.
          5. Create a temporary session binding only the **unchanged**
             shortcuts — this signals KDE to forget the old assignments
             for changed IDs.
          6. Close the temporary session.
          7. Create a new permanent session binding the **full** desired
             set (changed IDs now carry the new ``preferred_trigger``).
          8. Verify the result with ``ListShortcuts``.

        The backend transitions to the new session transparently;
        callers continue to use the same ``PortalBackend`` instance.

        .. note::
           KDE Plasma 6.3 has a known bug where clearing an *empty*
           shortcut set fails.  If *all* shortcuts have changed and the
           intermediate set would be empty, this method logs a warning
           and falls back — the caller should direct the user to
           reconfigure via the desktop's own settings.
        """
        # 1. Read existing assignments from the live session.
        existing = await self._session_list_shortcuts(self._session)
        existing_by_id = {sid: props for sid, props in existing}
        log.debug("reconfigure_v1: existing shortcuts: %s",
                  {sid: props.get("trigger", props.get("trigger_description", "?"))
                   for sid, props in existing})

        # 2. Build the desired set.
        saved_portal_shortcuts = dict(self._portal_shortcuts)
        self._portal_shortcuts.clear()
        desired = self._build_shortcut_list(new_hotkey, new_extra_bindings)
        new_portal_shortcuts = dict(self._portal_shortcuts)
        self._portal_shortcuts.update(saved_portal_shortcuts)
        log.debug("reconfigure_v1: desired shortcuts: %s",
                  {s[0]: s[1].get("preferred_trigger", s[1].get("trigger", "?")).value
                   for s in desired})

        # Build lookup: portal shortcut ID → STT-Flow hotkey string.
        stt_hotkey_by_sid = {_SHORTCUT_ID: new_hotkey}
        for action_id, hk in new_extra_bindings.items():
            pname = _portal_action(action_id)
            if pname:
                stt_hotkey_by_sid[pname] = hk

        # 3. Identify changed shortcut IDs.
        changed_ids = set()
        for sid, props in desired:
            old = existing_by_id.get(sid)
            if old is not None:
                old_desc = old.get("trigger_description", "")
                expected_stt = stt_hotkey_by_sid.get(sid, "")
                if old_desc and expected_stt and self._trigger_description_matches(old_desc, expected_stt):
                    log.debug("reconfigure_v1:   %s unchanged (matches: %r)", sid, old_desc)
                else:
                    log.debug("reconfigure_v1:   %s changed: old=%r expected=%r",
                              sid, old_desc, expected_stt)
                    changed_ids.add(sid)
            else:
                log.debug("reconfigure_v1:   %s is new (not in existing)", sid)
                # Will be added in the final bind.

        if not changed_ids:
            log.info("reconfigure_v1: no shortcuts changed (all match existing)")
            return

        log.info("reconfigure_v1: %d shortcut(s) changed: %s",
                 len(changed_ids), changed_ids)

        unchanged = [s for s in desired if s[0] not in changed_ids]

        # Empty-set binding may not clear old shortcuts on some DEs.
        if not unchanged:
            log.debug(
                "reconfigure_v1: all shortcuts changed — inserting"
                " placeholder bindings for intermediate step"
            )
            # Create dummy placeholders so the intermediate bind isn't
            # empty.  Use an impossibly obscure key combo (4 modifiers +
            # F24) that no real configuration will ever use.  These will
            # be replaced by the real bindings in the final step.
            placeholder = []
            dummy = self._portal_trigger_for_hotkey("<ctrl>+<shift>+<alt>+<cmd>+f24")
            for sid, props in desired:
                placeholder.append([sid, {
                    "description": props.get("description", self._variant("s", "")),
                    "preferred_trigger": self._variant("s", dummy),
                }])
            unchanged = placeholder
            log.debug("reconfigure_v1: using %d placeholder(s) for intermediate bind",
                      len(placeholder))
            await self._close_session()
        else:
            # 4. Close current session.
            await self._close_session()

            # 5–6. Temp session with only unchanged shortcuts.
            try:
                await self._bind_and_close(unchanged)
                log.info("reconfigure_v1: intermediate bind closed (%d unchanged)",
                         len(unchanged))
            except Exception as exc:
                log.warning("reconfigure_v1: intermediate bind failed: %s", exc)
                # Continue to final bind anyway.

        # Let the portal settle between sessions.
        delay = self._reconfigure_delay if reconfigure_delay is None else reconfigure_delay
        if delay > 0:
            await asyncio.sleep(delay)

        # 7. Create new permanent session with the full desired set.
        self._portal_shortcuts.clear()
        self._portal_shortcuts.update(new_portal_shortcuts)

        create_result = await self._portal_request(
            self._bus, "CreateSession", "a{sv}",
            [{"session_handle_token":
              self._variant("s", "s" + uuid.uuid4().hex)}],
        )
        self._session = create_result["session_handle"].value

        print("\n  The desktop portal should now open with the assigned shortcut keys.")
        print("  If a key shows as \"disabled\", it may be a client limitation.")
        print("  You can manually adjust it in the portal or choose a different key.\n")
        try:
            bind_result = await self._portal_request(
                self._bus, "BindShortcuts", "oa(sa{sv})sa{sv}",
                [self._session, desired, "", {}],
            )
        except PortalError as exc:
            # GNOME may return code 2 — treat as success.
            if "response=2" in str(exc):
                log.debug("reconfigure_v1: final BindShortcuts code=2 — treating as success")
                bind_result = {}
            else:
                raise
        assigned = bind_result.get("shortcuts")
        if assigned is not None and not any(
                item[0] == _SHORTCUT_ID for item in assigned.value):
            raise PortalError("Reconfigure v1: portal did not return the STT-Flow shortcut")

        self._hotkey = new_hotkey
        self._extra_bindings = new_extra_bindings
        self._ready = True

        # 8. Verify — compare each returned shortcut against what we sent.
        verify = await self._session_list_shortcuts(self._session)
        verify_map = dict(verify)
        requested_ids = {s[0] for s in desired}
        for sid_str, props in verify_map.items():
            desc = props.get("trigger_description", props.get("trigger", ""))
            if sid_str in requested_ids:
                # Find what we requested for this ID.
                req_val = None
                for rid, rprops in desired:
                    if rid == sid_str:
                        req_val = rprops.get("preferred_trigger", rprops.get("trigger", ""))
                        if hasattr(req_val, 'value'):
                            req_val = req_val.value
                        break
                if req_val and self._trigger_description_matches(desc, req_val):
                    log.debug("post-reconfigure %s: OK  (%r)", sid_str, desc)
                else:
                    log.warning("post-reconfigure %s: MISMATCH  got=%r  expected=%r",
                                sid_str, desc, req_val)
            else:
                log.debug("post-reconfigure %s: in portal but not in requested set", sid_str)

    async def _close_session(self):
        """Close the current portal session without resetting callbacks."""
        if not self._session or not self._bus:
            return
        from dbus_fast import Message
        try:
            await asyncio.wait_for(self._bus.call(Message(
                destination=_PORTAL_BUS_NAME, path=self._session,
                interface=_SESSION_IFACE, member="Close",
            )), timeout=2)
        except Exception:
            log.debug("_close_session failed", exc_info=True)
        self._session = None
        self._ready = False

    def _debug_template_match(self, description: str, stt_hotkey: str) -> list[str]:
        """Return per-template diagnostics for *description* vs *stt_hotkey*."""
        lines = []
        for tpl in self._trigger_templates:
            tokens = self._extract_key_tokens(description, template=tpl)
            if tokens is None:
                lines.append(f"template {tpl!r}: format did not match description")
                continue
            our_raw = _strip_tags(stt_hotkey).lower().replace("<", "").replace(">", "")
            norm_tokens = [self._normalize_key_name(t) for t in tokens]
            norm_extracted = "+".join(norm_tokens)
            norm_ours = "+".join(
                self._normalize_key_name(p) for p in our_raw.split("+")
            )
            if norm_extracted == norm_ours:
                lines.append(f"template {tpl!r} → tokens {tokens} → MATCH")
            else:
                lines.append(
                    f"template {tpl!r} → tokens {tokens} → "
                    f"normalised {norm_extracted!r} != ours {norm_ours!r}"
                )
        return lines

    def _key_in_description(self, stt_hotkey: str, desc_lower: str) -> bool:
        """Check if the key from *stt_hotkey* appears in *desc_lower*.

        Tries both the bare STT-Flow key name and the portal accelerator
        name (e.g. ``grave``).  Used by GNOME and unknown-Desktop paths.
        """
        parts = _strip_tags(stt_hotkey).lower().split("+")
        key_name = parts[-1].strip("<>")
        if key_name in desc_lower:
            return True
        try:
            portal_name = portal_shortcut_from_hotkey(stt_hotkey).lower()
            if portal_name and portal_name in desc_lower:
                return True
        except ValueError:
            pass
        return False

    def _exact_match(self, stt_hotkey: str, desc_lower: str) -> bool:
        """Exact match after normalisation (KDE style)."""
        clean = _strip_tags(stt_hotkey).lower().replace("<", "").replace(">", "")
        return clean == desc_lower

    def _extract_key_tokens(self, description: str,
                             template: str | None = None) -> list[str] | None:
        """Extract key tokens from *description* using a trigger template
        and placeholder (default ``{key}``).

        If *template* is ``None``, the primary template is used.

        Examples::

            template                description            result
            ────────                ───────────            ──────
            ``{key}``               ``grave``           →  ``["grave"]``
            ``Press {key}``         ``Press grave``     →  ``["grave"]``
            ``{key}+{key}``         ``Ctrl+A``          →  ``["Ctrl", "A"]``
            ``{key}+{key}``         ``Ctrl+Shift+A``    →  ``None`` (mismatch)

        Returns ``None`` when the template doesn't match or the number
        of extracted tokens differs from the number of placeholders.
        """
        tpl = template if template is not None else self._trigger_template
        ph = self._trigger_placeholder
        parts = tpl.split(ph)
        count = len(parts) - 1  # number of placeholder occurrences
        if count < 1:
            return None

        # Build a regex that captures each placeholder.
        import re as _re
        pattern_parts = [_re.escape(p) for p in parts]
        pattern = "(.+?)".join(pattern_parts)
        m = _re.fullmatch(pattern, description)
        if not m:
            return None
        tokens = list(m.groups())
        return tokens if len(tokens) == count else None

    @staticmethod
    def _normalize_key_name(name: str) -> str:
        """Map a key name to canonical (lowercased STT‑Flow) form.

        Handles STT‑Flow names (`` ` ``), portal accelerator names
        (``GRAVE``), and display names from various environments
        (``grave``, ``Grave``).  Strips ``<>`` brackets used by
        some templates.
        """
        lower = name.lower().strip().replace("<", "").replace(">", "")
        return _KEY_CANONICAL.get(lower, lower)

    def _match_with_template(self, description: str, stt_hotkey: str,
                              template: str) -> bool | None:
        """Try to match *description* against *stt_hotkey* using one
        template.  Returns ``True`` on match, ``False`` on mismatch,
        ``None`` if the template doesn't match the description format.
        """
        tokens = self._extract_key_tokens(description, template=template)
        if tokens is None:
            return None  # template doesn't fit this description
        norm_tokens = [self._normalize_key_name(t) for t in tokens]
        norm_extracted = "+".join(norm_tokens)
        our_raw = _strip_tags(stt_hotkey).lower().replace("<", "").replace(">", "")
        norm_ours = "+".join(
            self._normalize_key_name(p) for p in our_raw.split("+")
        )
        return norm_extracted == norm_ours

    def _trigger_description_matches(self, description: str, stt_hotkey: str) -> bool:
        """Check if a ``trigger_description`` matches an STT-Flow hotkey.

        Tries each template in ``_trigger_templates`` in order.  If the
        user explicitly set templates and none match, returns ``False``
        (no fallback).  Otherwise falls back to the old strategies.
        """
        log.debug("TDM desc=%r hotkey=%r explicit=%s templates=%s",
                  description, stt_hotkey, self._template_explicit, self._trigger_templates)
        any_matched_format = False
        for tpl in self._trigger_templates:
            result = self._match_with_template(description, stt_hotkey, tpl)
            if result is True:
                return True
            if result is False:
                any_matched_format = True

        # If any explicit template matched the format but values differed,
        # it's a real mismatch — no fallback.
        if self._template_explicit and any_matched_format:
            return False
        if self._template_explicit:
            return False
        if self._exact_match(stt_hotkey, description.lower()):
            return True
        return self._key_in_description(stt_hotkey, description.lower())

    async def _verify_and_sync(self):
        """After BindShortcuts, check if KDE honoured our preferred triggers.

        Calls ``ListShortcuts`` and compares the actual triggers against
        what we requested.  If any differ, runs the two-session workaround
        (``reconfigure_v1``) to force KDE to adopt the new values.

        Only runs when ``self._auto_sync`` is True (set via the
        ``auto_sync`` constructor parameter).
        """
        log.debug("_verify_and_sync: auto_sync=%s strict=%s", self._auto_sync, self._strict_matching)
        try:
            actual = await self.list_shortcuts()
        except Exception as exc:
            log.warning("auto_sync: could not read shortcuts: %s", exc)
            return

        # Debug: log every shortcut and every key returned.
        log.debug("auto_sync: ListShortcuts returned %d shortcut(s)", len(actual))
        for sid, props in actual:
            log.debug("auto_sync:   shortcut %s properties: %s", sid, props)

        # Build a map of what we requested — store the original STT-Flow
        # hotkey string so we can match it against trigger_description.
        requested_stt = {}
        try:
            requested_stt[_SHORTCUT_ID] = self._hotkey
            log.debug("auto_sync: requested %s = %r (STT-Flow)", _SHORTCUT_ID, self._hotkey)
        except ValueError as exc:
            log.warning("auto_sync: invalid main hotkey %r: %s", self._hotkey, exc)
        for action_id, hotkey_str in self._extra_bindings.items():
            pname = _portal_action(action_id)
            if not pname:
                continue
            requested_stt[pname] = hotkey_str
            log.debug("auto_sync: requested %s = %r (STT-Flow)", pname, hotkey_str)

        # Compare.  Prefer machine-readable trigger keys for exact match;
        # fall back to heuristic match on ``trigger_description``.
        MACHINE_KEYS = ("trigger", "preferred_trigger", "accel")
        mismatches = []
        for sid, props in actual:
            expected_stt = requested_stt.get(sid)
            if expected_stt is None:
                log.debug("auto_sync:   %s: no requested value to compare", sid)
                continue

            # Try machine-readable keys first (exact match).
            actual_raw = ""
            actual_key_used = None
            for k in MACHINE_KEYS:
                v = props.get(k)
                if v:
                    actual_raw = v
                    actual_key_used = k
                    break

            if actual_raw:
                # Machine key present — compare portal-accelerator forms.
                expected_accel = portal_shortcut_from_hotkey(expected_stt)
                log.debug("auto_sync:   %s: machine key '%s' = %r, expected accel = %r",
                          sid, actual_key_used, actual_raw, expected_accel)
                if actual_raw != expected_accel:
                    mismatches.append((sid, actual_raw, expected_stt, actual_key_used))
            else:
                # Only ``trigger_description`` — use heuristic match.
                desc = props.get("trigger_description", "")
                if not desc:
                    log.debug("auto_sync:   %s: no trigger info at all — treating as mismatch", sid)
                    mismatches.append((sid, "(no trigger assigned)", expected_stt, "trigger_description"))
                    continue
                log.debug("auto_sync:   %s: trigger_description = %r, expected STT = %r",
                          sid, desc, expected_stt)
                if not self._trigger_description_matches(desc, expected_stt):
                    mismatches.append((sid, desc, expected_stt, "trigger_description"))

        log.debug("mismatches=%d out_of=%d", len(mismatches), len(actual))

        # Check for missing shortcuts (portal has fewer than requested).
        expected_count = len(requested_stt)
        if expected_count > len(actual):
            missing = set(requested_stt.keys()) - {sid for sid, _ in actual}
            log.warning("auto_sync: portal has %d shortcut(s), expected %d — missing: %s",
                        len(actual), expected_count, missing)
            for sid in missing:
                mismatches.append((sid, "(not registered)", requested_stt.get(sid, "?"), "missing"))

        if not mismatches:
            log.info("auto_sync: shortcuts already synchronized (checked %d shortcut(s))",
                     len(actual))
            return

        # Print mismatches to the user, with template diagnostics.
        print("\n  Trigger mismatch(es) between STT-Flow config and desktop portal:")
        for sid, actual_t, expected_t, key_used in mismatches:
            print(f"    {sid}: desktop has {actual_t!r}, STT-Flow wants {expected_t!r}")
            if key_used == "trigger_description" and self._template_explicit:
                detail = self._debug_template_match(actual_t, expected_t)
                for line in detail:
                    print(f"      {line}")

        if self._strict_matching:
            templates_str = ", ".join(repr(t) for t in self._trigger_templates)
            print(
                f"\n  One or more shortcuts could not be matched against the"
                f" trigger templates.\n"
                f"  Templates: [{templates_str}]\n"
                f"  Placeholder: {self._trigger_placeholder!r}\n"
                f"  See per-shortcut diagnostics above for details.\n"
                f"  To continue despite this mismatch, set\n"
                f"    wayland_globalshortcuts_strict_trigger_matching: false\n"
                f"  in the config and re-run.",
                file=sys.stderr,
            )
            sys.exit(1)

        if not self._auto_reconfigure:
            print("  Auto-reconfigure disabled — not attempting to update shortcuts.")
            return

        log.warning(
            "auto_sync: %d shortcut(s) differ — running two-session workaround",
            len(mismatches),
        )

        # Run the two-session workaround to force the desktop to adopt our values.
        try:
            await self.reconfigure_v1(self._hotkey, self._extra_bindings,
                                       reconfigure_delay=self._reconfigure_delay)
            log.info("auto_sync: resync completed successfully")
        except Exception as exc:
            log.error("auto_sync: resync failed: %s", exc)
            print("  Warning: Could not update shortcuts via workaround.")
            print("  Use your desktop's shortcut settings to fix this manually.", file=sys.stderr)
            if self._exit_on_fail:
                sys.exit(1)

    async def configure_shortcuts(self, parent_window: str = "") -> bool:
        """Open the desktop's native shortcut configuration UI (portal v2+).

        Returns True if the dialog close was detected automatically (via
        the portal's Response signal).  Returns False if the portal did
        not return a request handle — in that case the caller should
        prompt the user for terminal confirmation after the editor closes.

        In either case, call ``list_shortcuts()`` to read the result.
        Requires portal version >= 2.  Raises ``PortalError`` otherwise.
        """
        if self._portal_version < 2:
            raise PortalError("ConfigureShortcuts requires portal v2+")
        from dbus_fast import Message, MessageType
        import uuid

        from dbus_fast import Message
        reply = self._check_reply(await self._bus.call(Message(
            destination=_PORTAL_BUS_NAME, path=_PORTAL_PATH,
            interface=_PORTAL_IFACE, member="ConfigureShortcuts",
            signature="osa{sv}",
            body=[self._session, parent_window, {}],
        )), "ConfigureShortcuts")
        log.debug("ConfigureShortcuts: editor opened (reply body=%s)", reply.body)

        # The portal may or may not return a request handle depending on
        # the implementation (GNOME does, KDE does not).  If we got one,
        # wait for the Response signal.
        if reply.body and isinstance(reply.body[0], str) and reply.body[0].startswith("/"):
            handle = reply.body[0]
            log.debug("ConfigureShortcuts: got request handle %s — waiting for Response", handle)
            future = asyncio.get_running_loop().create_future()
            self._pending[handle] = future
            try:
                await asyncio.wait_for(future, timeout=36000)
                log.debug("ConfigureShortcuts: Response received — dialog closed")
                return True
            except asyncio.TimeoutError:
                log.debug("ConfigureShortcuts: Response timed out")
            finally:
                self._pending.pop(handle, None)
            return True

        log.debug("ConfigureShortcuts: no request handle — caller must prompt user")
        return False

    async def list_shortcuts(self):
        """Return all shortcuts currently bound in this session.

        Returns a list of ``(shortcut_id, props_dict)`` tuples where
        *props_dict* contains keys like ``trigger``, ``trigger_description``,
        ``preferred_trigger``, and ``description`` (the actual values, not
        Variants).

        Available since portal v1.
        """
        return await self._session_list_shortcuts(self._session)

    def clear_shortcuts_changed(self):
        """Reset the shortcuts-changed event so it can be awaited again."""
        self._shortcuts_changed.clear()

    async def wait_shortcuts_changed(self, timeout: float | None = None) -> bool:
        """Wait until ShortcutsChanged fires or *timeout* seconds elapse.

        Returns True if the event was set, False on timeout.
        """
        try:
            await asyncio.wait_for(self._shortcuts_changed.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            return False
        return True

    def _emit(self, pressed):
        if self._held == pressed:
            return
        self._held = pressed
        if self._on_shortcut:
            try:
                self._on_shortcut(pressed)
            except Exception:
                log.exception("Portal shortcut callback failed")

    def _on_message(self, msg):
        from dbus_fast import MessageType
        if msg.message_type != MessageType.SIGNAL:
            return
        if msg.interface == _REQUEST_IFACE and msg.member == "Response":
            future = self._pending.get(msg.path)
            if future is not None and not future.done():
                future.set_result(msg.body)
            else:
                self._early[msg.path] = msg.body
            return
        if (msg.interface == _PORTAL_IFACE and msg.path == _PORTAL_PATH
                and msg.member in ("Activated", "Deactivated")
                and len(msg.body) >= 2
                and msg.body[0] == self._session):
            shortcut_name = msg.body[1]
            if shortcut_name == _SHORTCUT_ID:
                self._emit(msg.member == "Activated")
            elif shortcut_name in self._portal_shortcuts:
                action_id = self._portal_shortcuts[shortcut_name]
                # Strip "stt_flow_" prefix for the action handler.
                short = action_id[len("stt_flow_"):] if action_id.startswith("stt_flow_") else action_id
                if self._on_action and msg.member == "Activated":
                    try:
                        self._on_action(short)
                    except Exception:
                        log.exception("Portal action callback failed for %s", action_id)
        # ShortcutsChanged fires when the user modifies bindings via the
        # desktop's own configuration UI (e.g. KDE System Settings).
        if (msg.interface == _PORTAL_IFACE and msg.path == _PORTAL_PATH
                and msg.member == "ShortcutsChanged"
                and len(msg.body) >= 1
                and msg.body[0] == self._session):
            log.info("Portal shortcuts changed (via ShortcutsChanged signal)")
            self._shortcuts_changed.set()

    async def _add_match(self, bus, rule):
        from dbus_fast import Message
        reply = await bus.call(Message(
            destination="org.freedesktop.DBus", path="/org/freedesktop/DBus",
            interface="org.freedesktop.DBus", member="AddMatch",
            signature="s", body=[rule],
        ))
        self._check_reply(reply, "AddMatch")

    async def _portal_request(self, bus, member, signature, body):
        from dbus_fast import Message
        options = dict(body[-1])
        options["handle_token"] = self._variant("s", "r" + uuid.uuid4().hex)
        body = [*body[:-1], options]
        reply = self._check_reply(await bus.call(Message(
            destination=_PORTAL_BUS_NAME, path=_PORTAL_PATH,
            interface=_PORTAL_IFACE, member=member,
            signature=signature, body=body,
        )), member)
        if not reply.body or not isinstance(reply.body[0], str):
            raise PortalError(f"{member}: missing D-Bus request handle")
        handle = reply.body[0]
        if handle in self._early:
            return self._unpack_response(member, self._early.pop(handle))

        future = asyncio.get_running_loop().create_future()
        self._pending[handle] = future
        stop_task = asyncio.create_task(self._stop_event.wait())
        try:
            done, _ = await asyncio.wait((future, stop_task),
                                         return_when=asyncio.FIRST_COMPLETED)
            if stop_task in done:
                raise asyncio.CancelledError()
            return self._unpack_response(member, future.result())
        finally:
            self._pending.pop(handle, None)
            stop_task.cancel()
            try:
                await stop_task
            except asyncio.CancelledError:
                pass

    @staticmethod
    def _variant(signature, value):
        from dbus_fast import Variant
        return Variant(signature, value)

    @staticmethod
    def _check_reply(reply, what):
        from dbus_fast import MessageType
        if reply is None:
            raise PortalError(f"No D-Bus reply to {what}")
        if reply.message_type == MessageType.ERROR:
            reason = reply.body[0] if reply.body else reply.error_name
            raise PortalError(f"{what}: {reply.error_name}: {reason}")
        return reply

    @staticmethod
    def _unpack_response(member, signal_body):
        if len(signal_body) < 2:
            raise PortalError(f"{member}: malformed portal response (body={signal_body!r})")
        code, results = signal_body
        if code != 0:
            raise PortalError(
                f"{member} rejected by desktop portal "
                f"(response={code}, details={results!r})"
            )
        return results

    @staticmethod
    async def probe(bus):
        """Check whether the GlobalShortcuts portal interface is available.

        Returns True if the portal supports the interface, False otherwise.
        Does not modify any state.
        """
        from dbus_fast import Message, MessageType
        reply = await bus.call(Message(
            destination=_PORTAL_BUS_NAME,
            path=_PORTAL_PATH,
            interface="org.freedesktop.DBus.Introspectable",
            member="Introspect",
        ))
        if reply.message_type == MessageType.ERROR:
            return False
        body = reply.body[0] if reply.body else ""
        return _PORTAL_IFACE in body

    @staticmethod
    async def probe_interface(bus, timeout=2):
        """Probe for GlobalShortcuts and return version info.

        *timeout* is the maximum wait in seconds (default 2).
        Returns (available: bool, version: int) where version is 0
        when unavailable.
        """
        from dbus_fast import Message, MessageType
        try:
            reply = await asyncio.wait_for(bus.call(Message(
                destination=_PORTAL_BUS_NAME,
                path=_PORTAL_PATH,
                interface="org.freedesktop.DBus.Properties",
                member="Get",
                signature="ss",
                body=[_PORTAL_IFACE, "version"],
            )), timeout=timeout)
        except asyncio.TimeoutError:
            return False, 0
        if reply.message_type == MessageType.ERROR:
            return False, 0
        try:
            version = reply.body[0].value
            return True, int(version)
        except (TypeError, ValueError, IndexError, AttributeError):
            return False, 0
