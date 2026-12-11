# Startup time

## What affects startup speed

The client's startup time is dominated by a single step: opening the audio
stream via PortAudio (sounddevice). This happens during `AudioRecorder`
construction, which calls `sd.RawInputStream()` + `.start()` — these trigger
CoreAudio (macOS), WASAPI (Windows), or ALSA (Linux) to initialize the
selected microphone.

Total startup time is typically:

| Scenario | Time |
|---|---|
| Fast mic, compiled binary (Nuitka) | ~0.1s |
| Fast mic, running from Python | ~0.2–0.4s |
| Slow mic (e.g. Nisheng M3 on macOS) | ~1.5–2.0s |

## Why some mics are slow

The delay is in the audio driver, not in the application. Different
microphones and audio interfaces take different amounts of time to open
a stream via CoreAudio:

- **Yeti X** — opens in ~0.07s
- **Nisheng M3** — opens in ~1.6s on the same machine

This is hardware-dependent. USB microphones, Bluetooth headsets, aggregate
devices, and pro audio interfaces all have different initialization times
depending on their driver implementation.

## What is NOT the bottleneck

We measured this with per-section timers. The following are not significant
contributors to startup time:

- Module imports (all combined: ~0.08s)
- Hotkey backend setup (macOS Quartz event tap: ~0.001s)
- Config loading (~0.005s)
- Device name matching / index resolution (~0.000s)
- Prompt registry init (~0.000s)
- Dispatcher creation (~0.02s)

## Workarounds

- **Use a different microphone** — try one with a faster driver if startup
  time matters.
- **Compile a binary** — Nuitka eliminates Python's ~0.08s import overhead,
  and the PortAudio init is the only remaining cost.

## Measuring your own startup

If you want to see where time goes on your system, add timing prints around
sections of `main()` in `stt_flow/main.py` — particularly the
`AudioRecorder(...)` constructor.
