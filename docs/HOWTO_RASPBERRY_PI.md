# Raspberry Pi

## Display server

Raspberry Pi OS supports three display server modes, depending on how
you configure it:

| Mode | Description | STT-Flow backend |
|------|-------------|-----------------|
| **X11** | Traditional X display server. Full key grabbing support. | `x11` (native) |
| **Wayland** | Modern display server. Pi OS defaults to this on Bookworm+. Compositors: Labwc (official), Wayfire (community). | `wayland` with Labwc or Wayfire backends |
| **XWayland** | Compatibility layer that runs X11 apps on Wayland. X11 key grabs (`XGrabKey`) do NOT work here. | Not supported |

## Backend support

STT-Flow supports each display mode through a dedicated backend:

### Wayland (Labwc / Wayfire)

The default Wayland compositors on Pi OS are **Labwc** (officially
shipped) and **Wayfire** (community). Both are supported.

On Labwc and Wayfire, STT-Flow does not use the GlobalShortcuts portal
(no portal exists for these compositors). Instead, it writes keybindings
directly to the compositor's configuration file:

- **Labwc**: ``~/.config/labwc/rc.xml`` — keybindings are added as
  ``<keybind key="...">`` entries that call the STT-Flow D-Bus control
  service.
- **Wayfire**: ``~/.config/wayfire.ini`` — keybindings are added in the
  ``[command]`` section with ``binding_`` / ``repeatable_binding_``
  prefixes.

Both support **push-to-talk** via keyboard repeat detection. Labwc
repeats commands at ~25 Hz while a key is held; Wayfire's
``repeatable_binding_`` prefix provides the same effect.

Use ``wayland_backend`` in config to force a specific sub-backend:

```json
"wayland_backend": "labwc"
// or
"wayland_backend": "wayfire"
```

### X11

When running in X11 mode (``labwc -s exit && startx`` or setting the
display server to X11 in ``raspi-config``), the X11 backend is used
automatically. It grabs keys via ``XGrabKey`` and can suppress events.

### XWayland (limited support)

XWayland is a compatibility layer — it lets X11 applications run on a
Wayland session, but **X11 key grabs are not forwarded** by Wayland.
This means the ``x11`` backend **will not detect hotkeys** when running
through XWayland. This is a known Wayland limitation, not a bug in
STT-Flow.

If you are on Wayland with XWayland and the hotkey is not detected,
either:

1. Use the native Wayland backend (preferred) — see the Wayland section
   above. This works with Labwc or Wayfire.
2. Fall back to the ``pynput`` backend, which reads raw key events from
   ``/dev/input/*`` and bypasses the display server entirely. Note that
   pynput **cannot suppress** key events — they reach the focused
   application.

```bash
stt-flow --set hotkey_backend pynput
```

## Microphone / audio

Raspberry Pi OS does not include PortAudio by default, and may not
include a sound server at all depending on the image. You need:

1. **PortAudio** — the library ``sounddevice`` uses to access audio
   hardware.
2. **A sound server** — PipeWire or PulseAudio — to route audio from
   hardware (especially Bluetooth) to PortAudio.

### 1. Install PortAudio

```bash
sudo apt install libportaudio2
```

Without sudo:
```bash
stt-flow --install-portaudio
```

### 2. Install a sound server (if missing)

Check what you have:

```bash
pactl info 2>/dev/null && echo "PulseAudio/PipeWire present" || echo "No sound server found"
```

If nothing is present, install PipeWire (recommended):

```bash
sudo apt install pipewire pipewire-pulse pipewire-alsa wireplumber
```

Then reboot or restart the user session.

### 3. Bluetooth headset microphone (e.g. Bose)

Pair the headset in Bluetooth settings, then change its profile to
**Headset / Hands-Free (HFP/HSP)** in Sound settings (A2DP is
playback-only and does not expose the microphone).

List available microphones:

```bash
pactl list sources short
```

Record a test:

```bash
parecord --device=bluez_input.XX:XX:XX:XX:XX:XX --file-format=wav /tmp/test.wav
```

(Replace the MAC address with your device's from ``pactl list sources short``.)

### 4. Verify STT-Flow can see it

```bash
stt-flow --microphone list
```

For more details on Bluetooth setup and troubleshooting, see
``docs/HOWTO_LINUX_AUDIO.md``.
