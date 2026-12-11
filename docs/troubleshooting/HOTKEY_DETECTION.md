# Hotkey Detection Troubleshooting

## How hotkey detection works

STT-Flow detects hotkeys using a **backend** — a piece of code that listens
for key presses. There are two levels of backend selection:

### Platform backend (`hotkey_backend`)

Selects the display-server family:

| Backend | Platform | How it detects keys | Suppresses events? |
|---------|----------|-------------------|---------------------|
| `wayland` | Linux (Wayland) | Portal GlobalShortcuts / compositor config / GNOME GSettings | Yes |
| `x11` | Linux (X11) | X11 passive grabs (`XGrabKey`) | Yes |
| `windows` | Windows | Low-level keyboard hook (`WH_KEYBOARD_LL`) | Yes |
| `macos` | macOS | Quartz event tap (CGEventTap) | Yes |
| `pynput` | Any | Reads `/dev/input/*` (kernel-level) | No |

The default (`auto`) picks the right backend for your platform.

### Wayland sub-backend (`wayland_backend`)

When using the Wayland platform backend, you can further select which
Wayland implementation to use. This is useful when the GlobalShortcuts
portal is unavailable or you want to test a specific backend:

| Sub-backend | Environment | How it works |
|-------------|-------------|-------------|
| `portal` | KDE / GNOME (newer) | GlobalShortcuts D-Bus portal — registers shortcuts with the desktop |
| `gnome` | GNOME (any version) | GSettings-based native backend — writes shortcuts via ``gsettings`` |
| `labwc` | Labwc compositor | Writes keybindings to ``~/.config/labwc/rc.xml`` |
| `wayfire` | Wayfire compositor | Writes keybindings to ``~/.config/wayfire.ini`` |
| `dbus_only` | Any | Starts the D-Bus control service only — no auto-registration |
| `""` (auto) | Any | Probes portal, then GNOME, then Labwc — matches your environment |

Examples:

```json
"hotkey_backend": "wayland",
"wayland_backend": "portal"
```

```json
"hotkey_backend": "wayland",
"wayland_backend": "gnome"
```

### Disabling the portal without forcing a sub-backend

```json
"use_globalshortcuts_when_available": false
```

When ``false``, the portal is skipped and the client falls through to
the next available backend (GNOME GSettings, Labwc, or Wayfire config,
depending on what is detected).

## Why your hotkey might not be detected

### Raspberry Pi / Wayland users

If you're running Raspberry Pi OS with the default Wayland compositor
(Labwc), the `x11` backend won't work. Use the Wayland platform backend
instead — it supports Labwc natively:

```bash
stt-flow --set hotkey_backend wayland
# Optionally force the Labwc sub-backend:
stt-flow --set wayland_backend labwc
```

See ``docs/raspberry_pi.md`` for more details.

### Other Wayland compositors

If you're on a Wayland desktop (GNOME, KDE, etc.) and the hotkey isn't
detected:

1. First try forcing the Wayland backend:
   ```bash
   stt-flow --set hotkey_backend wayland
   ```
2. If that doesn't help, try a specific sub-backend:
   ```bash
   stt-flow --set wayland_backend gnome  # or portal, labwc, wayfire
   ```
3. If you need to bypass automatic registration entirely (e.g. the
   portal or GSettings probe fails), use ``dbus_only``:
   ```bash
   stt-flow --set wayland_backend dbus_only
   ```
   This starts only the D-Bus control service. You must register
   shortcuts manually in your desktop's settings, pointing them at
   ``gdbus call --session --dest org.sttflow ...`` commands.
4. If your compositor is detected but unsupported (e.g. Sway, Hyprland,
   River, Cage), the client will print a message like:
   ```
   Detected compositor: sway.
   STT-Flow does not have a native backend for this compositor.
   ```
   In that case, use ``dbus_only`` to start the D-Bus control service
   without auto-registration. You must then add keybindings manually
   in your compositor's own config file, pointing them at ``gdbus``
   commands. The available D-Bus methods are:

   | Method | Description |
   |--------|-------------|
   | ``org.sttflow.Control.Toggle`` | Start/stop recording (toggle mode) |
   | ``org.sttflow.Control.Activate`` | Start recording (PTT press) |
   | ``org.sttflow.Control.Deactivate`` | Stop recording (PTT release) |
   | ``org.sttflow.Control.Pause`` | Pause/resume the hotkey listener |
   | ``org.sttflow.Control.PauseRecording`` | Pause/resume an active recording |
   | ``org.sttflow.Control.ToggleMode`` | Switch between PTT and toggle mode |
   | ``org.sttflow.Control.CyclePromptLeft`` | Previous LLM prompt |
   | ``org.sttflow.Control.CyclePromptRight`` | Next LLM prompt |
   | ``org.sttflow.Control.ToggleLLM`` | Toggle LLM post-processing |
   | ``org.sttflow.Control.ReloadPrompts`` | Reload prompts from disk |

   Example shortcut command for your compositor config:
   ```bash
   gdbus call --session --dest org.sttflow --object-path /org/sttflow/Control --method org.sttflow.Control.Toggle
   ```

   The ``dbus_only`` backend prints these commands automatically on
   startup. The unsupported-compositor warning will not appear again
   once you set this:
   ```bash
   stt-flow --set wayland_backend dbus_only
   ```
5. As a last resort, fall back to ``pynput``:
   ```bash
   stt-flow --set hotkey_backend pynput
   ```

### General troubleshooting

0. Run the system inspection command to see what STT-Flow detects:

   ```bash
   stt-flow --inspect-system
   ```

   This prints your display server, desktop environment, portal version,
   installed typing tools, and more — useful context before digging deeper.

1. Check which backend is being used by looking at the startup logs:
   ```
   Hotkey backend: x11
   ```
2. Try forcing a different backend with `--hotkey-backend`.
3. Ensure the required package is installed (pynput for the pynput
   backend, python-xlib for the X11 backend).

## How pynput works

Unlike the native backends, pynput doesn't interact with your display
server at all. On Linux, it reads from `/dev/input/*` — the raw device
files your keyboard uses to send events to the kernel. This is the same
stream of data that your display server (Wayland or X11) reads from.

This means pynput works on **any** display server, but it also means
pynput **cannot suppress the event** — the key press reaches both
pynput AND whatever application is currently focused. Native backends
can intercept and stop the event before it reaches other apps.

## Choosing a hotkey that doesn't conflict

Since pynput doesn't suppress events, and even native backends can't
always grab every key combination, it's a good idea to choose a hotkey
that most applications don't use. A good default is:

- **Ctrl + Shift + Space**

This combination is rarely used by other applications and is unlikely
to conflict. Avoid single-key hotkeys or common shortcuts like
Ctrl+C, Ctrl+V, or Alt+Tab.

To set a different hotkey:

```bash
./run.sh --set-hotkey
```

Or manually:

```bash
./run.sh --set hotkey "<ctrl>+<shift>+space"
```

## Quick reference

| Symptom | Likely cause | Fix |
|---------|-------------|-----|
| Hotkey not detected on Raspberry Pi | Wayland, auto-detect failed | Force ``hotkey_backend: wayland`` (see ``docs/raspberry_pi.md``) |
| Hotkey not detected on GNOME/KDE Wayland | Portal not available or blocked | Set ``wayland_backend: gnome`` or ``wayland_backend: portal`` |
| Hotkey triggers other apps | Backend can't suppress events | Choose a rarer hotkey combo, or use a native backend |
| No backend works | All probes failed | Use ``wayland_backend: dbus_only`` and register shortcuts manually |
| "pynput" backend not found | Package not installed | Activate venv, then ``uv pip install pynput`` (or use full binary) |
