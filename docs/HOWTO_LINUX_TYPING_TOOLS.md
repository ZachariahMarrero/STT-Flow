# Linux Typing Tools for STT-Flow

STT-Flow needs a keyboard input tool to paste transcribed text at the cursor.
Which tool you need depends on your display server (X11 or Wayland). This page
explains the available tools, how they work, and how to install them.

**First step — inspect your system:**

```bash
stt-flow --inspect-system
```

This prints your display server, desktop environment, portal availability,
installed typing tools, and other relevant information. As you read through
the sections below, compare the output against the table to understand which
tools apply to your setup.

## Quick reference

| Tool | X11 | Wayland | Needs daemon | Install |
|---|---|---|---|---|---|
| **RemoteDesktop portal** | No | Yes | No | Built-in (no install needed) |
| **wtype** | No | Yes | No | `sudo apt install wtype` |
| **xdotool** | Yes | No | No | `sudo apt install xdotool` |
| **ydotool** | Yes | Yes | Yes (`ydotoold`) | `sudo apt install ydotool` |

**Recommendation:** On Wayland, the **RemoteDesktop portal** is easiest 
— it requires no installation or daemon, and is automatically detected.
If the portal is unavailable, **wtype** is the best alternative (needs no
daemon, works directly with the compositor). On X11 use **xdotool**.

---

## RemoteDesktop portal (recommended for Wayland)

The RemoteDesktop portal is a D-Bus interface provided by the desktop
environment (``org.freedesktop.portal.RemoteDesktop``). It allows
applications to simulate keyboard input without installing any external
tools. It is available on most modern desktop environments (GNOME, KDE, etc.), and is automatically detected
by STT-Flow.

### How it works

STT-Flow opens a RemoteDesktop session, requests keyboard injection
permission, and sends key events. The desktop shows a permission dialog
on first use — once approved, the session persists for the lifetime of
the client.

### Advantages over CLI tools

- **No installation required** — the portal is part of the desktop
  environment.
- **No daemon** — unlike ydotool, no background process is needed.
- **Works where CLI tools don't** — wtype, xdotool, and ydotool often
  fail on GNOME and KDE due to security restrictions or missing protocols.
  The portal is the officially supported keyboard injection method on
  these desktops and works reliably.

### Configuration

STT-Flow detects the portal automatically. If it is available, it is
used as the preferred typing backend. To force it:

```bash
stt-flow --set linux_type_backend remote_desktop_portal_protocol
```

If the permission dialog was dismissed or denied, delete the session
and re-authorise by setting the backend again.

### Performance

The portal types one character per D-Bus call (no batching), so it is
slower than wtype/xdotool/ydotool which handle the full text in one
shot. This is typically not noticeable for dictation-length text. If
you experience slow typing, install ``wtype`` — it will be preferred
over the portal automatically.

---

## wtype (Wayland, no daemon)

**Project:** https://github.com/atx/wtype *(accessed 2026-11-19)*

**License:** MIT  
**Language:** C  

wtype is a minimal Wayland-native tool that simulates keyboard input via the
`wlr-virtual-keyboard` protocol. It is the closest equivalent of `xdotool type`
for Wayland.

### How it works

wtype connects to the Wayland compositor, creates a virtual keyboard device,
and sends key press/release events to the currently focused window. The
compositor must support the `zwp_virtual_keyboard_v1` protocol (most wlroots-
based compositors do: Wayfire, Labwc, Sway, Hyprland).

### Installation

```bash
sudo apt install wtype
```

**No sudo?** Download the binary from the project's GitHub releases page and
place it in `~/.local/bin/` (this directory must be in your `PATH`).

### Usage

```bash
# Type text
wtype "Hello world"

# Press Ctrl+C
wtype -M ctrl c -m ctrl

# Press and release a named key
wtype -P left -p left
```

---

## xdotool (X11 only)

**Project:** https://github.com/jordansissel/xdotool *(accessed 2026-11-19)*

**License:** BSD 3-Clause  
**Language:** C  

xdotool is the standard X11 keyboard and mouse automation tool. It uses X11's
XTEST extension and other Xlib functions.

### How it works

xdotool sends fake keyboard and mouse events directly to the X server. It can
also search for windows, move/resize them, and read window properties.

**Does not work on Wayland.** See the project's README for details.

### Installation

```bash
sudo apt install xdotool
```

**No sudo?** Download a binary from the GitHub releases page and place it in
`~/.local/bin/`.

### Usage

```bash
# Type text
xdotool type "Hello world"

# Send a key combination
xdotool key ctrl+l

# Type into a specific window
xdotool search --name "Firefox" windowactivate --sync key ctrl+l
```

---

## ydotool (works on both, needs daemon)

**Project:** https://github.com/ReimuNotMoe/ydotool *(accessed 2026-11-19)*

**License:** AGPLv3  
**Language:** C  

ydotool is a display-server-agnostic automation tool. It works on X11,
Wayland, and even a plain text console. Unlike the other tools, it requires a
background daemon (`ydotoold`) to function.

### How it works

ydotool uses the Linux kernel's `uinput` framework to create virtual input
devices. The `ydotoold` daemon holds a persistent virtual device open, and
`ydotool` sends commands to it over a Unix socket.

Because it works at the kernel level (through `/dev/uinput`), it is not limited
to any display server — it works everywhere.

### Why a daemon?

When a virtual input device is created via `uinput`, the graphical environment
needs time to recognise and enable it. By keeping a persistent daemon with an
always-open virtual device, ydotool avoids the delay of creating a new device
for every command. The daemon is optional for basic use but strongly
recommended for reliable, low-latency operation.

### Permissions

The `ydotoold` daemon needs access to `/dev/uinput`. This usually means either:

- Running the daemon as root (e.g. via the systemd system service)
- Adding a udev rule that grants your user access to `/dev/uinput`

The `ydotool` client communicates with the daemon over a Unix socket — no
special permissions needed for the client itself.

### Starting the daemon

**With systemd (user service):**

```bash
systemctl --user enable --now ydotool.service
```

**Manually (as root):**

```bash
sudo ydotoold
```

**As your own user (with udev rule):**

```bash
ydotoold --socket-path="$HOME/.ydotool_socket" --socket-own="$(id -u):$(id -g)"
```

Then set the socket path in your environment:

```bash
export YDOTOOL_SOCKET="$HOME/.ydotool_socket"
```

### Installation

```bash
sudo apt install ydotool
```

Or build from source (see the project README for dependencies):

```bash
git clone https://github.com/ReimuNotMoe/ydotool.git
cd ydotool
mkdir build && cd build
cmake ..
make -j$(nproc)
sudo make install
```

**No sudo?** Build from source with a custom install prefix:

```bash
cmake .. -DCMAKE_INSTALL_PREFIX=~/.local
make -j$(nproc)
make install
```

Then ensure `~/.local/bin` is in your `PATH`.

### Usage

```bash
# Type text
ydotool type "Hello world"

# Press a key (using kernel keycodes from input-event-codes.h)
ydotool key 28:1 28:0   # Enter key

# Press a key combination (Ctrl+Alt+F1)
ydotool key 29:1 56:1 59:1 59:0 56:0 29:0
```

Keycodes are defined in `/usr/include/linux/input-event-codes.h`.
The format is `KEYCODE:1` for press, `KEYCODE:0` for release.

---

## Which one should I use?

1. **On Wayland:** The RemoteDesktop portal is often the easiest option — it
   requires no installation and is automatically detected. However, it types
   one character at a time and can feel slower than CLI tools. If you want
   faster typing, install ``wtype``; STT-Flow will prefer it over the portal
   automatically when available.
2. **On X11:** Install `xdotool`. It is the standard tool with the most
   features.
3. **Need something that works on both:** Install `ydotool` with its daemon.
   This is useful if you switch between display servers or need features that
   wtype/xdotool do not provide.
4. **Custom backend:** If you have a script or tool that accepts text via
   command line, set ``"linux_type_backend": "custom"`` and
   ``"custom_typer_command": "your-tool --input {text}"`` in config.

---

## Appendix: gdbus performance on Labwc

Labwc repeats configured commands at approximately 25 Hz while a key is held
(default `repeatRate`). Each invocation calls `gdbus`, which incurs a small
but measurable overhead. The table below was measured on a Raspberry Pi 5
running Labwc (toggle mode, single `gdbus` call per press):

```
TIMEFORMAT='Elapsed: %3R s | CPU: %3U user + %3S system'
time gdbus call --session \
  --dest org.sttflow \
  --object-path /org/sttflow/Control \
  --method org.sttflow.Control.Activate
```

| Metric | Per invocation | At 25 Hz |
|---|---|---|
| Wall-clock time | ~9 ms | ~225 ms cumulative |
| CPU time | ~6 ms | ~150 ms/second |
| Single-core CPU utilisation | — | ~15 % |

The CPU overhead is modest (~15 % of one core on a Pi 5). On more powerful
hardware it will be lower.

STT‑Flow automatically detects the configured ``repeatRate`` and
``repeatDelay`` from ``rc.xml`` at startup and adjusts its internal debounce
and initial repeat timer accordingly (unless you set
``wayland_labwc_repeat_debounce_ms`` or ``wayland_labwc_repeat_delay_ms``
explicitly). This prevents double‑toggles in toggle mode and ensures the
push‑to‑talk heartbeat timer starts with the correct initial delay.

If this is a concern, you can:

- Use **toggle mode** (the default). A single press starts recording; the
  key can be released immediately. No repeated commands are sent.
- Disable key repeat entirely by setting `"wayland_labwc_repeat_rate": 0`
  and `"wayland_labwc_overwrite_repeat": true` in your config. This affects
  all keyboard shortcuts, not just STT-Flow.
- Adjust the repeat rate to a lower frequency with the same config keys.

### External manipulation of repeatRate

Other applications, updates, or manual edits to ``rc.xml`` may change the
``repeatRate`` after STT-Flow has started.  A higher rate means more
``gdbus`` invocations per second; a rate of 0 means no repeats at all
(which breaks push-to-talk).

If you notice unexpected behaviour (rapid toggling, no response to held
keys, unusually high CPU), check the current ``repeatRate`` in your
``rc.xml``:

```bash
grep repeatRate ~/.config/labwc/rc.xml
```

The simplest workaround is to switch to **toggle mode** (press F7 or set
``"toggle_mode": true`` in config.json).  Toggle mode uses a single press
to start and another to stop — no repeats are needed, so the ``repeatRate``
has no effect on STT-Flow's behaviour.

### Push-to-talk limitation (Labwc heartbeat mode)

Labwc does not support separate ``keydown`` and ``keyup`` actions for the
same key — defining both a press and a release binding for the same
shortcut causes one to be silently ignored.  Consequently, STT-Flow
cannot use native key-up events to stop recording in push-to-talk mode.

Instead, the ``repeatRate`` keyboard repeat events are used as a heartbeat:
while the key is held, repeats arrive periodically and keep the recording
alive.  When the key is released, repeats stop and the recording ends.

Because the keyboard only repeats the **most recently pressed key**,
pressing **any** other key while holding the push-to-talk key will
interrupt the heartbeat and cause the recording to stop.

If you frequently need to press other keys while dictating, use
**toggle mode** instead (press the toggle mode hotkey — F7 by
default — or set ``"toggle_mode": true`` in config.json).
