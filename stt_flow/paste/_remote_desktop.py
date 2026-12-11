"""RemoteDesktop portal text injection backend.

Uses ``org.freedesktop.portal.RemoteDesktop`` to request keyboard injection
access and type text via ``NotifyKeyboardKeysym``.  Works on any compositor
that implements the portal (KDE, GNOME, etc.) without external executables
or special permissions.
"""

import asyncio
import logging
import threading
import uuid

from dbus_fast import BusType, Message, MessageType, Variant
from dbus_fast.aio import MessageBus

log = logging.getLogger(__name__)

_PORTAL_BUS = "org.freedesktop.portal.Desktop"
_PORTAL_PATH = "/org/freedesktop/portal/desktop"
_PORTAL_IFACE = "org.freedesktop.portal.RemoteDesktop"
_REQUEST_IFACE = "org.freedesktop.portal.Request"
_SESSION_IFACE = "org.freedesktop.portal.Session"

KEYBOARD = 1
PRESSED = 1
RELEASED = 0


class RemoteDesktopError(RuntimeError):
    pass


class RemoteDesktopCancelError(RemoteDesktopError):
    """User cancelled the portal authorization dialog."""
    pass


class RemoteDesktopInjector:
    """Portal-based keyboard input injector.

    Call ``start()`` to obtain keyboard access, then ``type_text()`` to
    inject keystrokes.  Call ``close()`` to release the session.

    The session is kept alive across multiple injections; do not create a
    new session for every transcription.
    """

    def __init__(self, app_id: str = "org.sttflow.STTFlow",
                 restore_token: str | None = None):
        self._app_id = app_id
        self._restore_token = restore_token
        self._bus = None  # dbus_fast.aio.MessageBus
        self._session: str | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._pending: dict[str, asyncio.Future] = {}
        self._early: dict[str, tuple] = {}
        self._stop_event = asyncio.Event()
        self._capabilities: dict | None = None
        self._version = 0

    # ── public API ────────────────────────────────────────────────

    def start(self) -> dict | None:
        """Create a RemoteDesktop session, request keyboard access, and
        authorise it.  Returns the ``results`` dict from ``Start``.

        Blocks until the portal responds.  The internal event loop
        continues running in a background thread after ``start`` returns,
        keeping the D-Bus connection alive for subsequent ``type_text``
        calls.
        """
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._stop_event = asyncio.Event()
        try:
            result = self._loop.run_until_complete(self._start_async())
            # Keep the loop alive in a daemon thread.
            self._thread = threading.Thread(
                target=self._run_loop, daemon=True,
                name="stt-flow-rd-injector",
            )
            self._thread.start()
            return result
        except Exception:
            self._loop.close()
            self._loop = None
            raise

    def _run_loop(self):
        """Keep the asyncio event loop alive in a background thread."""
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._stop_event.wait())

    def type_text(self, text: str, delay: float = 0.01):
        """Type *text* by injecting each character's XKB keysym.

        *delay* is the pause between key-down / key-up pairs in seconds.
        """
        if not self._session or not self._bus or not self._loop:
            raise RemoteDesktopError("Injector not started")
        future = asyncio.run_coroutine_threadsafe(
            self._type_text_async(text, delay), self._loop,
        )
        future.result()

    def close(self):
        """Close the RemoteDesktop session."""
        if not self._session or not self._bus or not self._loop:
            self._stop_loop()
            return
        # Close the session before stopping the loop.
        async def _close():
            await self._bus.call(Message(
                destination=_PORTAL_BUS,
                path=self._session,
                interface=_SESSION_IFACE,
                member="Close",
            ))
        try:
            asyncio.run_coroutine_threadsafe(_close(), self._loop).result(timeout=5)
        except Exception:
            log.debug("RemoteDesktop session close failed", exc_info=True)
        self._session = None
        self._stop_loop()

    def _stop_loop(self):
        if self._loop and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._stop_event.set)
        if self._thread:
            self._thread.join(timeout=3)
        self._loop = None

    @staticmethod
    def check_available() -> bool:
        """Return True if the RemoteDesktop portal interface exists."""
        try:
            import dbus_fast
            async def _probe():
                bus = dbus_fast.aio.MessageBus(bus_type=dbus_fast.BusType.SESSION)
                await bus.connect()
                try:
                    reply = await bus.call(Message(
                        destination=_PORTAL_BUS,
                        path=_PORTAL_PATH,
                        interface="org.freedesktop.DBus.Properties",
                        member="Get",
                        signature="ss",
                        body=[_PORTAL_IFACE, "version"],
                    ))
                    return reply.message_type != MessageType.ERROR
                finally:
                    bus.disconnect()
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            ok = loop.run_until_complete(_probe())
            loop.close()
            asyncio.set_event_loop(None)
            log.debug("RemoteDesktop check_available: %s", ok)
            return ok
        except Exception as exc:
            log.debug("RemoteDesktop check_available failed: %s", exc)
            return False

    def capabilities(self) -> dict:
        """Return a dict with ``version``, ``keyboard`` (bool), etc."""
        return dict(self._capabilities or {})

    # ── async internals ───────────────────────────────────────────

    async def _start_async(self) -> dict:
        self._loop = asyncio.get_running_loop()
        self._bus = await self._connect()
        self._bus.add_message_handler(self._on_message)

        # Probe capabilities.
        self._capabilities = await self._get_capabilities()
        if not self._capabilities.get("keyboard"):
            raise RemoteDesktopError(
                "Portal does not advertise keyboard access"
            )

        # 1. Create session.
        session_token = "s" + uuid.uuid4().hex
        results = await self._portal_request(
            "CreateSession", "a{sv}",
            [{"session_handle_token": Variant("s", session_token)}],
        )
        self._session = results["session_handle"]

        # 2. Select devices (keyboard only).
        opts = {
            "types": Variant("u", KEYBOARD),
        }
        if self._capabilities.get("version", 1) >= 2:
            if self._restore_token:
                opts["restore_token"] = Variant("s", self._restore_token)
            opts["persist_mode"] = Variant("u", 2)
        await self._portal_request(
            "SelectDevices", "oa{sv}",
            [self._session, opts],
        )

        # 3. Start and authorise.
        print("\n  A permission dialog should appear — approve keyboard access to enable typing.")
        print("  If the dialog does not appear, try refocusing this terminal window.\n")
        results = await self._portal_request(
            "Start", "osa{sv}",
            [self._session, "", {}],
        )
        devices = results.get("devices", 0)
        if not (devices & KEYBOARD):
            raise RemoteDesktopError("Keyboard access was not granted")

        # Save new restore token if provided.
        new_token = results.get("restore_token")
        if new_token:
            self._restore_token = new_token

        log.info("RemoteDesktop keyboard access granted (session %s)", self._session)
        return results

    _MODIFIER_KEYS = (0xFFE1, 0xFFE2, 0xFFE3, 0xFFE4, 0xFFE9, 0xFFEA, 0xFFEB, 0xFFEC)

    # Characters that require Shift on a US keyboard layout, mapped to
    # their unshifted base-keysym codepoint.  We press Shift explicitly
    # around these keysyms instead of relying on the portal to handle it.
    _SHIFT_NEEDED = {
        'A': 'a', 'B': 'b', 'C': 'c', 'D': 'd', 'E': 'e',
        'F': 'f', 'G': 'g', 'H': 'h', 'I': 'i', 'J': 'j',
        'K': 'k', 'L': 'l', 'M': 'm', 'N': 'n', 'O': 'o',
        'P': 'p', 'Q': 'q', 'R': 'r', 'S': 's', 'T': 't',
        'U': 'u', 'V': 'v', 'W': 'w', 'X': 'x', 'Y': 'y', 'Z': 'z',
        '!': '1', '@': '2', '#': '3', '$': '4', '%': '5',
        '^': '6', '&': '7', '*': '8', '(': '9', ')': '0',
        '_': '-', '+': '=', '{': '[', '}': ']', '|': '\\',
        ':': ';', '"': "'", '<': ',', '>': '.', '?': '/',
        '~': '`',
    }

    async def _type_text_async(self, text: str, delay: float):
        for char in text:
            base = self._SHIFT_NEEDED.get(char)
            if base is not None:
                base_keysym = ord(base)
                await self._keysym(0xFFE1, PRESSED)   # Shift_L press
                await self._keysym(base_keysym, PRESSED)
                await self._keysym(base_keysym, RELEASED)
                await self._keysym(0xFFE1, RELEASED)  # Shift_L release
            else:
                keysym = self._unicode_to_keysym(char)
                await self._keysym(keysym, PRESSED)
                await self._keysym(keysym, RELEASED)
            if delay:
                await asyncio.sleep(delay)
        # Ensure no modifiers are left pressed (KDE RemoteDesktop portal
        # can lose release events for modifier keys).
        for mod in self._MODIFIER_KEYS:
            await self._keysym(mod, RELEASED)

    async def _keysym(self, keysym: int, state: int):
        reply = await self._bus.call(Message(
            destination=_PORTAL_BUS,
            path=_PORTAL_PATH,
            interface=_PORTAL_IFACE,
            member="NotifyKeyboardKeysym",
            signature="oa{sv}iu",
            body=[self._session, {}, keysym, state],
        ))
        if reply.message_type == MessageType.ERROR:
            raise RemoteDesktopError(
                f"NotifyKeyboardKeysym failed: {reply.error_name}"
            )

    # ── D-Bus helpers ─────────────────────────────────────────────

    async def _connect(self):
        from dbus_fast.aio import MessageBus
        bus = await MessageBus(bus_type=BusType.SESSION).connect()

        # Register with the portal so GNOME knows our identity.
        try:
            reply = await bus.call(Message(
                destination=_PORTAL_BUS,
                path=_PORTAL_PATH,
                interface="org.freedesktop.host.portal.Registry",
                member="Register",
                signature="sa{sv}",
                body=[self._app_id, {}],
            ))
            if reply.message_type == MessageType.ERROR:
                log.debug("Portal registration not supported: %s", reply.error_name)
        except Exception as exc:
            log.debug("Portal registration failed: %s", exc)

        # Add match rules for portal signals.
        await self._add_match(bus,
            "type='signal',interface='org.freedesktop.portal.Request',"
            "member='Response',path_namespace='/org/freedesktop/portal/desktop/request'")
        await self._add_match(bus,
            "type='signal',interface='org.freedesktop.portal.RemoteDesktop',"
            "path='/org/freedesktop/portal/desktop'")

        return bus

    async def _add_match(self, bus, rule: str):
        reply = await bus.call(Message(
            destination="org.freedesktop.DBus",
            path="/org/freedesktop/DBus",
            interface="org.freedesktop.DBus",
            member="AddMatch",
            signature="s",
            body=[rule],
        ))
        if reply.message_type == MessageType.ERROR:
            raise RemoteDesktopError(f"AddMatch failed: {reply.error_name}")

    async def _portal_request(self, method: str, signature: str, body: list):
        """Make a portal method call and wait for the Response signal."""
        token = "r" + uuid.uuid4().hex
        options = dict(body[-1])
        options["handle_token"] = Variant("s", token)
        body = [*body[:-1], options]

        reply = await self._bus.call(Message(
            destination=_PORTAL_BUS,
            path=_PORTAL_PATH,
            interface=_PORTAL_IFACE,
            member=method,
            signature=signature,
            body=body,
        ))
        if reply.message_type == MessageType.ERROR:
            raise RemoteDesktopError(
                f"{method} failed: {reply.error_name}"
            )
        if not reply.body or not isinstance(reply.body[0], str):
            raise RemoteDesktopError(f"{method}: missing D-Bus request handle")
        handle = reply.body[0]

        if handle in self._early:
            return self._unpack(method, self._early.pop(handle))

        future = self._loop.create_future()
        self._pending[handle] = future
        stop_task = asyncio.create_task(self._stop_event.wait())
        try:
            done, _ = await asyncio.wait(
                (future, stop_task),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if stop_task in done:
                raise asyncio.CancelledError()
            return self._unpack(method, future.result())
        finally:
            self._pending.pop(handle, None)
            stop_task.cancel()
            try:
                await stop_task
            except asyncio.CancelledError:
                pass

    def _on_message(self, msg):
        if msg.message_type != MessageType.SIGNAL:
            return
        if msg.interface == _REQUEST_IFACE and msg.member == "Response":
            future = self._pending.get(msg.path)
            if future is not None and not future.done():
                future.set_result(msg.body)
            else:
                self._early[msg.path] = msg.body

    @staticmethod
    def _unpack(method: str, signal_body: tuple):
        if len(signal_body) < 2:
            raise RemoteDesktopError(f"{method}: malformed portal response")
        code, results = signal_body
        if code == 1:
            raise RemoteDesktopCancelError(
                f"Keyboard access was denied by the user"
            )
        if code != 0:
            raise RemoteDesktopError(
                f"{method} rejected by desktop portal "
                f"(response={code}, details={results!r})"
            )
        # Unwrap Variant values so callers get plain Python types.
        unwrapped = {}
        for k, v in results.items():
            if hasattr(v, 'value'):
                unwrapped[k] = v.value
            else:
                unwrapped[k] = v
        return unwrapped

    async def _get_capabilities(self) -> dict:
        try:
            reply = await self._bus.call(Message(
                destination=_PORTAL_BUS,
                path=_PORTAL_PATH,
                interface="org.freedesktop.DBus.Properties",
                member="Get",
                signature="ss",
                body=[_PORTAL_IFACE, "version"],
            ))
            if reply.message_type != MessageType.ERROR:
                self._version = reply.body[0].value
            reply2 = await self._bus.call(Message(
                destination=_PORTAL_BUS,
                path=_PORTAL_PATH,
                interface="org.freedesktop.DBus.Properties",
                member="Get",
                signature="ss",
                body=[_PORTAL_IFACE, "AvailableDeviceTypes"],
            ))
            devices = 0
            if reply2.message_type != MessageType.ERROR:
                devices = reply2.body[0].value
            return {
                "version": self._version,
                "keyboard": bool(devices & KEYBOARD),
            }
        except Exception as exc:
            log.debug("Could not probe RemoteDesktop capabilities: %s", exc)
            return {"version": 0, "keyboard": False}

    @staticmethod
    def _unicode_to_keysym(char: str) -> int:
        special = {
            "\n": 0xFF0D,
            "\t": 0xFF09,
            "\r": 0xFF0D,
            "\b": 0xFF08,
        }
        if char in special:
            return special[char]
        codepoint = ord(char)
        if 0x20 <= codepoint <= 0x7E or 0xA0 <= codepoint <= 0xFF:
            return codepoint
        if codepoint < 0x20 or codepoint == 0x7F:
            raise ValueError(f"Unsupported control character: {char!r}")
        return 0x01000000 | codepoint
