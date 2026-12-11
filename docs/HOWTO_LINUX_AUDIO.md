# Linux Audio Stack (Raspberry Pi / general)

## Overview

On Linux, audio flows through several layers before reaching your
application. Understanding them helps diagnose microphone issues.

```
Application (STT-Flow)
       ↓
sounddevice (Python library)
       ↓
PortAudio (cross-platform audio I/O library)
       ↓
ALSA (kernel-level audio driver — talks to hardware)
       ↓
Hardware (USB mic, Bluetooth, 3.5mm jack)
```

On modern desktops, **PulseAudio** or **PipeWire** sits between PortAudio
and ALSA to provide mixing, routing, and Bluetooth support.

### PortAudio

PortAudio is the library that ``sounddevice`` uses internally. It is a
thin wrapper around the system's audio API:

- **Linux**: speaks to ALSA directly (or via PulseAudio/PipeWire if
  ``pulseaudio-alsa`` or ``pipewire-alsa`` is installed).
- **macOS**: speaks to CoreAudio.
- **Windows**: speaks to WDM/MME or WASAPI.

STT-Flow requires PortAudio. Install it with:

```bash
sudo apt install libportaudio2
```

Or without sudo:

```bash
stt-flow --install-portaudio
```

### PulseAudio vs PipeWire

**PulseAudio** is the traditional Linux sound server. It manages
audio sources (microphones) and sinks (speakers), routes audio
between applications, and handles Bluetooth audio profiles.

**PipeWire** is the modern replacement. It does everything PulseAudio
does (via a PulseAudio-compatible layer called ``pipewire-pulse``) and
also handles video (screen sharing, Wayland). Most distributions now
ship PipeWire by default (Ubuntu 22.04+, Fedora 34+, Raspberry Pi OS
Bookworm+).

| Feature | PulseAudio | PipeWire |
|---------|-----------|----------|
| Audio mixing and routing | Yes | Yes |
| Bluetooth HFP/HSP microphone | Yes | Yes |
| Video / screen capture | No | Yes |
| Low-latency pro-audio | Limited | Yes |
| Default in Pi OS Bookworm+ | No | Yes |

If you are on PipeWire, ``pactl`` commands still work because
``pipewire-pulse`` provides a PulseAudio-compatible socket.

### How they connect

PortAudio can talk to ALSA directly (``libportaudio2`` + kernel driver).
But ALSA alone cannot do Bluetooth or route audio between applications.
That is why a sound server is needed.

The chain with PipeWire:

```
sounddevice → PortAudio → pipewire-alsa → PipeWire → ALSA → Hardware
```

Or with PulseAudio:

```
sounddevice → PortAudio → pulseaudio-alsa → PulseAudio → ALSA → Hardware
```

Without the ``*-alsa`` bridge package, PortAudio talks directly to ALSA
and will **not** see PipeWire/PulseAudio virtual devices — including
Bluetooth microphones.

---

## Original setup notes (Raspberry Pi + Bluetooth headset)

These are the original step-by-step notes. They assume you are on
Raspberry Pi OS Bookworm with PipeWire already installed.

```bash
# 1. Install PortAudio and audio troubleshooting/compatibility tools
sudo apt update
sudo apt install libportaudio2 pulseaudio-utils libspa-0.2-bluetooth pipewire-alsa
```

- ``libportaudio2`` — the library ``sounddevice`` needs.
- ``pulseaudio-utils`` — provides ``pactl``, ``parecord``, etc. (works
  with both PulseAudio and PipeWire).
- ``libspa-0.2-bluetooth`` — PipeWire's Bluetooth backend (needed for
  Bluetooth microphone support).
- ``pipewire-alsa`` — bridges PipeWire to ALSA so PortAudio can see
  PipeWire devices.

```bash
# 2. Pair and connect the headphones using Bluetooth settings.
#    In Sound settings, select the "Headset / Hands-Free (HFP/HSP)" profile
#    so the microphone is enabled (A2DP is playback-only).
```

Bluetooth headsets have two profiles:
- **A2DP** — high-quality audio output only. No microphone.
- **HFP/HSP** — headset profile with microphone (lower quality audio).

You must select HFP/HSP for the microphone to appear. You can switch
back to A2DP when you only need to hear audio.

```bash
# 3. Check that PipeWire exposes the microphone
pactl list sources short
pactl list cards
```

``pactl list sources short`` shows all input devices. The 
microphone should appear as a ``bluez_input.*`` source.

``pactl list cards`` shows the Bluetooth card and its available
profiles. Verify that "Headset Head Unit (HFP)" appears.

```bash
# 4. Test-record through PipeWire's PulseAudio-compatible interface
parecord --device=bluez_input.C8:7B:23:52:DC:B9 \
  --file-format=wav /tmp/microphone-test.wav

# Speak into the mic, then press Ctrl+C to stop.
paplay /tmp/microphone-test.wav
```

If recording works, the microphone is correctly routed through PipeWire
to PortAudio.

```bash
# 5. Check whether ALSA exposes PipeWire to PortAudio/sounddevice
arecord -L | grep -i -E 'pipewire|pulse'
```

This lists ALSA devices. If ``pipewire`` or ``pulse`` appears, PortAudio
can see PipeWire through the ``pipewire-alsa`` bridge.

```bash
# If you installed pipewire-alsa, reboot before checking this again.
# Then list Python audio devices:
python3 -c "import sounddevice as sd; print(sd.query_devices()); print(sd.query_hostapis())"
```

STT-Flow's ``--microphone list`` command does the same thing.
