"""D-Bus control service for STT-Flow.

Registers an org.sttflow.Control service on the session bus so that
compositor keybindings can activate/deactivate/toggle dictation in an
already-running client via commands like::

    gdbus call --session \\
        --dest org.sttflow \\
        --object-path /org/sttflow/Control \\
        --method org.sttflow.Control.Activate
"""

import logging

log = logging.getLogger(__name__)

_DBUS_NAME = "org.sttflow"
_OBJECT_PATH = "/org/sttflow/Control"
_IFACE_NAME = "org.sttflow.Control"


class DBusControlService:
    """Exposes D-Bus methods for STT-Flow actions.

    Core recording methods (Activate/Deactivate/Toggle) use the
    *on_shortcut* / *on_toggle* callbacks.  Additional actions
    (pause, toggle_mode, cycle prompts, etc.) dispatch to the
    *on_action* callback with a string action name.

    Compositor keybindings call these via::

        gdbus call --session --dest org.sttflow \\
            --object-path /org/sttflow/Control \\
            --method org.sttflow.Control.<Action>
    """

    def __init__(self, on_shortcut=None, on_toggle=None, on_action=None):
        self._on_shortcut = on_shortcut
        self._on_toggle = on_toggle
        self._on_action = on_action
        self._bus = None
        self._held = False

    @property
    def running(self):
        return self._bus is not None

    async def start(self, bus):
        """Register the control interface on the session bus."""
        from dbus_fast.service import ServiceInterface, method

        self._bus = bus
        self._held = False

        class ControlInterface(ServiceInterface):
            def __init__(self, service):
                super().__init__(_IFACE_NAME)
                self._service = service

            @method()
            def Activate(self):
                log.debug("D-Bus action: Activate")
                self._service._on_activate()

            @method()
            def Deactivate(self):
                log.debug("D-Bus action: Deactivate")
                self._service._on_deactivate()

            @method()
            def Toggle(self):
                log.debug("D-Bus action: Toggle")
                self._service._on_toggle_internal()

            @method()
            def Pause(self):
                log.debug("D-Bus action: Pause")
                self._service._dispatch_action("pause")

            @method()
            def PauseRecording(self):
                log.debug("D-Bus action: PauseRecording")
                self._service._dispatch_action("pause_recording")

            @method()
            def ToggleMode(self):
                log.debug("D-Bus action: ToggleMode")
                self._service._dispatch_action("toggle_mode")

            @method()
            def CyclePromptLeft(self):
                log.debug("D-Bus action: CyclePromptLeft")
                self._service._dispatch_action("cycle_prompt_left")

            @method()
            def CyclePromptRight(self):
                log.debug("D-Bus action: CyclePromptRight")
                self._service._dispatch_action("cycle_prompt_right")

            @method()
            def ToggleLLM(self):
                log.debug("D-Bus action: ToggleLLM")
                self._service._dispatch_action("toggle_llm")

            @method()
            def ReloadPrompts(self):
                log.debug("D-Bus action: ReloadPrompts")
                self._service._dispatch_action("reload_prompts")

        interface = ControlInterface(self)
        self._bus.export(_OBJECT_PATH, interface)

        reply = await self._bus.request_name(_DBUS_NAME)
        if hasattr(reply, 'value') and reply.value == 1:
            log.debug("D-Bus name %s acquired", _DBUS_NAME)
        else:
            log.warning("Could not acquire D-Bus name %s (reply=%s)", _DBUS_NAME, reply)

    async def stop(self):
        """Release the D-Bus name and clean up."""
        if self._bus:
            try:
                await self._bus.release_name(_DBUS_NAME)
            except Exception:
                pass
            try:
                self._bus.unexport(_OBJECT_PATH)
            except Exception:
                pass
        self._bus = None

    def _dispatch_action(self, action: str):
        if self._on_action:
            try:
                self._on_action(action)
            except Exception:
                log.exception("D-Bus action '%s' callback failed")
        else:
            log.warning("No handler registered for action '%s'", action)

    def _on_activate(self):
        if self._on_shortcut:
            self._held = True
            try:
                self._on_shortcut(True)
            except Exception:
                log.exception("D-Bus activate callback failed")

    def _on_deactivate(self):
        if self._on_shortcut:
            self._held = False
            try:
                self._on_shortcut(False)
            except Exception:
                log.exception("D-Bus deactivate callback failed")

    def _on_toggle_internal(self):
        """Toggle always sends pressed — the application's on_wayland_shortcut
        decides start vs stop based on its own recording state."""
        if self._on_toggle:
            try:
                self._on_toggle()
            except Exception:
                log.exception("D-Bus toggle callback failed")
        elif self._on_shortcut:
            self._on_activate()
