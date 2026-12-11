# STT-Flow

A tiny, configurable dictation client. Cross-platform — Windows, macOS,
Linux (including **Raspberry Pi**).  Sub-second startup.  STT engine
optional — client-server architecture means you can swap the transcription
server without rebuilding the client.  Run the included ONNX Parakeet server,
point it at a third party API, or bring your own.

Native hotkey backends with event suppression on all platforms.
Clipboard-free pasting.  LLM cleanup with prompt profiles.

Fine-grained control at every stage — pre-roll, post-pad, hotkey
detection pause, toggle/push-to-talk, history, all configurable and
most toggleable live via hotkeys.


## Features

- **Global hotkey** — works in any app. Hold-to-record or toggle mode.
  Native backends with event suppression — the hotkey never reaches your active app.
- **Provider-agnostic STT** — point it at any HTTP endpoint: faster-whisper,
  OpenAI, Google Cloud, a custom model — swap with one config value.
- **Provider-agnostic LLM cleanup** — F10 toggles post-processing on/off. Lazy init, no
  overhead until you use it. Multiple prompt profiles (F8/F9).
- **Clipboard and Clipboard-free pasting** — Your clipboard is never touched unless configured.
- **History** — log what you want, when you want. Can record any combination of audio, transcript, LLM
  response, and metadata. Open with `--open-history`.
- **Standalone binary** — run compiled or not.

## Quick start

STT-Flow has two parts that run at the same time:

- **Client** — listens for a hotkey, records audio, sends it to the server,
  and pastes the transcription at your cursor.
- **Server** — does the actual speech-to-text work. Needs to be running
  before you start dictating.

Pick one of the two ways to run the client below, then start a server.
If you're new to this, start with the
[non-technical installation guide](docs/Nontechnical_users_installation_guide.md)
which covers everything step by step.

### Use a pre-built binary

Download the latest client release for your platform from the [Downloads](#downloads) table.
Double-click the file to run, or run it from a terminal. Since the binary
isn't code-signed, Windows and macOS will show a security warning the first
time — see [`docs/Platform_security_warnings.md`](docs/Platform_security_warnings.md)
for how to handle them.

### Run from source

Or run the uncompiled client from source:

```bash
git clone https://github.com/ZachariahMarrero/STT-Flow.git
cd STT-Flow
./scripts/setup.sh
./run.sh
```

*This is just as fast but takes up more disk space.*

On first launch you'll be prompted to set a hotkey and select your microphone.
After that, dictation just works. To change settings later:
```bash
./run.sh --set key value      # change a setting
./run.sh --show-config        # list all setting names
```

### Start a server

If you need a speech transcription server, there are two included in the source.
They're purpose-built for STT-Flow — model installation, onloading, and offloading
are handled automatically, so the server isn't always consuming system resources.
The ONNX Parakeet CPU server (25 European languages, auto-detect) runs directly on your machine (no Docker needed):

```bash
cd stt_servers/parakeet-onnx-server-cpu
./setup_host.sh       # one-time setup — installs deps, downloads model
./run.sh              # starts the server on http://127.0.0.1:8050
```

A CUDA GPU server is also in `stt_servers/parakeet-cuda/`.
See `docs/HOWTO_SETUP_server.md` for more options (Docker, cloud APIs, etc.).

### Optional: LLM post-processing

See `docs/HOWTO_SETUP_llm.md` to enable transcript cleanup with Ollama, llama.cpp, or any OpenAI-compatible provider. Toggle it on/off with F10 at runtime.

---

## Downloads

Pre-built binaries are published with each release. Download the one for your platform, then run it.

| Platform | Architecture | Download (full) | Download (thin) |
|----------|-------------|----------------|-----------------|
| Linux | x86_64 | [stt-flow-x86_64-linux.tar.gz](https://github.com/ZachariahMarrero/STT-Flow/releases/latest/download/stt-flow-x86_64-linux.tar.gz) | [stt-flow-x86_64-linux-no-extras.tar.gz](https://github.com/ZachariahMarrero/STT-Flow/releases/latest/download/stt-flow-x86_64-linux-no-extras.tar.gz) |
| Linux | ARM64 (aarch64) | [stt-flow-aarch64-linux.tar.gz](https://github.com/ZachariahMarrero/STT-Flow/releases/latest/download/stt-flow-aarch64-linux.tar.gz) | [stt-flow-aarch64-linux-no-extras.tar.gz](https://github.com/ZachariahMarrero/STT-Flow/releases/latest/download/stt-flow-aarch64-linux-no-extras.tar.gz) |
| macOS | Apple silicon (ARM64) | [stt-flow-arm64-macos.dmg](https://github.com/ZachariahMarrero/STT-Flow/releases/latest/download/stt-flow-arm64-macos.dmg) | [stt-flow-arm64-macos-no-extras.dmg](https://github.com/ZachariahMarrero/STT-Flow/releases/latest/download/stt-flow-arm64-macos-no-extras.dmg) |
| Windows | x86_64 | [stt-flow-x86_64-windows.exe](https://github.com/ZachariahMarrero/STT-Flow/releases/latest/download/stt-flow-x86_64-windows.exe) | [stt-flow-x86_64-windows-no-extras.exe](https://github.com/ZachariahMarrero/STT-Flow/releases/latest/download/stt-flow-x86_64-windows-no-extras.exe) |

Windows ARM64: No pre-built binary — GitHub Actions lacks a native ARM64 Windows runner (as of Oct 2026). To build your own, see the [compile guide](docs/HOWTO_compile.md) — the `scripts/compile.sh` script offers a managed experience and typically finishes in ~2 minutes.

The **thin** (`-no-extras`) variants use only native backends for hotkey
detection and text insertion and cannot copy to the clipboard. They're
~1.5 MB smaller.

### Verifying downloads

Each release includes a `SHA256SUMS` file and GitHub Artifact Attestations.

| Method | What it proves | What it does NOT prove |
|--------|---------------|----------------------|
| SHA-256 checksum | The file you downloaded is byte-for-byte identical to what was uploaded to the release. | **Does not prove origin.** If someone compromised the release page and replaced both the binary and the checksums file, `sha256sum -c` would still pass. |
| Artifact Attestation | The file was cryptographically signed by this repository's release workflow — it came from `ZachariahMarrero/STT-Flow`, built at a specific commit, on a specific date. The signature is logged in a public transparency log. An attacker would need to compromise this repository (or GitHub's signing infrastructure) to forge it. | It does NOT prove the binary is bug-free or safe to run — only that it's the authentic binary this project published. |

Use both for the strongest guarantee. Here's how:

**Via SHA-256 (works without GitHub CLI — checks integrity):**

```bash
# 1. Download the binary and the checksums file
curl -LO https://github.com/ZachariahMarrero/STT-Flow/releases/latest/download/stt-flow-x86_64-linux.tar.gz
curl -LO https://github.com/ZachariahMarrero/STT-Flow/releases/latest/download/SHA256SUMS

# 2. Verify the file matches what was uploaded
sha256sum -c SHA256SUMS --ignore-missing
```
If intact, you'll see `stt-flow-x86_64-linux.tar.gz: OK`. If tampered, it prints `FAILED`.

**Via GitHub CLI (checks provenance — requires [GitHub CLI](https://cli.github.com/) 2.30+):**

```bash
gh attestation verify downloaded-file --repo ZachariahMarrero/STT-Flow
```
This checks GitHub's signed certificate that the binary was built by this repository's workflow. It proves the file is authentic — not a lookalike from another source.

---

## Documentation

| Topic | File |
|---|---|
| Beginner's guide (step by step) | [`docs/Nontechnical_users_installation_guide.md`](docs/Nontechnical_users_installation_guide.md) |
| Server setup (Docker or host) | [`docs/HOWTO_SETUP_server.md`](docs/HOWTO_SETUP_server.md) |
| Client setup (Python or compiled) | [`docs/HOWTO_SETUP_client.md`](docs/HOWTO_SETUP_client.md) |
| LLM setup (Ollama, llama.cpp, vLLM) | [`docs/HOWTO_SETUP_llm.md`](docs/HOWTO_SETUP_llm.md) |

---

## CLI Commands

| Flag | Description |
|------|-------------|
| `--show-config` | Print current config. |
| `--set KEY VALUE` | Change a config value. |
| `--set-env KEY VALUE` | Set an env var in `.env`. |
| `--set-hotkey` | Interactively detect and set the hotkey. |
| `--microphone clear\|select\|test\|list\|info` | Manage microphone config. |
| `--inspect-system` | Print system information for debugging. |
| `--install-portaudio` | Download and configure PortAudio (no sudo). |
| `--init-config` | Create default config and prompts. |
| `--reset-config-to-default` | Overwrite config with defaults. |
| `--list-devices` | List audio input devices. |
| `--test-mic` | Record 3 seconds to test_recording.wav. |
| `--test-stt` | Record 3 seconds and transcribe. |
| `--list-llm-prompts` | List available prompt profiles. |
| `--create-llm-prompt` | Create a new LLM prompt interactively. |
| `--delete-llm-prompt NAME` | Delete a prompt profile. |
| `--open-history` | Open the history folder. |
| `--open-prompts` | Open the prompts folder. |
| `--config-path PATH` | Path to config file or directory. |
| `-v` / `-vv` | Verbosity (`-v` debug, `-vv` trace). |

---

## Configuration

Config lives at a platform-specific path.  Override with `--config-path PATH`.

| Platform | Config path |
|----------|-------------|
| Linux    | `~/.config/stt-flow/config.json` |
| macOS    | `~/Library/Application Support/stt-flow/config.json` |
| Windows  | `%APPDATA%/stt-flow/config.json` |

### Audio

| Key | Default | Description |
|-----|---------|-------------|
| `sample_rate` | `16000` | Sample rate (Hz) of the WAV sent to the STT server. |
| `channels` | `1` | Audio channels (mono). |
| `device_index` | `1` | Microphone device index. |
| `device_name` | `""` | Microphone name substring match. |
| `pre_roll_ms` | `200` | Ring buffer before hotkey press (ms). |
| `wav_sample_width` | `2` | 2 = 16-bit PCM, 4 = 32-bit float. |
| `min_audio_bytes` | `4096` | Minimum audio to send; shorter recordings are discarded. |

### Hotkey

| Key | Default | Description |
|-----|---------|-------------|
| `hotkey` | *(unset)* | Set at first run. Combination like `<ctrl>+<shift>+space`. Use `--set-hotkey`. |
| `pause hotkey` | `f6` | Pause hotkey detection. Press again to resume. |
| `pause_key` | `f5` | Pause/resume during a session. |
| `hotkey_backend` | `"auto"` | `auto`, `windows`, `macos`, `x11`, `wayland`, `pynput`. |
| `toggle_mode` | `false` | `f7` to switch live. Press once to start, again to stop. |

### Hotkey Backends

All backends are physically tested on their respective platforms.

| Backend | Platform | Suppression | Notes |
|---------|----------|-------------|-------|
| `windows` | Windows | Yes | Low-level `WH_KEYBOARD_LL` hook. |
| `macos` | macOS | Yes | Quartz event tap (needs Accessibility). |
| `x11` | Linux/X11 | Yes | `XGrabKey`. |
| `wayland` | Linux/Wayland | Yes | Multi-backend — see ``wayland_backend`` below. |
| `pynput` | Any | No | Reads `/dev/input/*`; no suppression. |

The Wayland platform backend supports several sub-backends via
the ``wayland_backend`` config key. All have been physically tested
on their target distributions and desktop environments:

| Sub-backend | Environment | Tested on |
|-------------|-------------|-----------|
| `portal` | KDE / GNOME (GlobalShortcuts v1 & v2) | Fedora (KDE), Ubuntu (GNOME) |
| `gnome` | GNOME (any version) | Ubuntu |
| `labwc` | Labwc compositor | Raspberry Pi OS |
| `wayfire` | Wayfire compositor | Raspberry Pi OS |
| `x11` | X11 | Raspberry Pi OS |
| `dbus_only` | Any (manual registration) | Cross-platform |

### STT Server

| Key | Default | Description |
|-----|---------|-------------|
| `stt_url` | `http://127.0.0.1:8050/transcribe` | STT endpoint. |
| `stt_response_format` | `""` | Dot-path to the text field, e.g. `"result.transcript"`. |
| `stt_field_name` | `"audio"` | Multipart field name for audio. |
| `stt_timeout` | `300` | HTTP timeout (seconds). |

### LLM Post-Processing

| Key | Default | Description |
|-----|---------|-------------|
| `llm_enabled` | `false` | Enable LLM cleanup. `F10` toggles at runtime. |
| `llm_provider` | `"openai_compatible"` | Provider type. |
| `llm_base_url` | `http://localhost:11434/v1` | API base URL. |
| `llm_api_key` | `""` | API key (store in `.env` instead!). |
| `llm_model` | `"llama3.2"` | Model name. |
| `llm_timeout` | `60` | HTTP timeout (seconds). |

### Paste

| Key | Default | Description |
|-----|---------|-------------|
| `paste_method` | `"auto"` | Type method. See `--help-paste`. |
| `clipboard_free` | `true` | Prefer typing over clipboard. |
| `preserve_clipboard` | `false` | Save/restore clipboard. |

### History
Each transcription can be logged with configurable artifacts.
Open the folder with `--open-history`.

| Key | Default | Description |
|-----|---------|-------------|
| `history_enabled` | `false` | Enable session logging. |
| `history_include` | `["transcript"]` | What to save: `audio`, `transcript`, `llm`, `metadata`. |

See `--help-config` for the full list of keys.

---
## Development

This project has been co-developed 99.9% with a self-hosted, local agent
AI (DeepSeek V4 Flash, before the 0731 update). The human role is
architectural design, feature design, and physical testing of features.
The agent implements initial versions, then refines them through
iterative Ralph loops as needed. Total inference cost: $0. Environmental impact is near zero — all
inference ran on hardware powered by solar energy. Estimated input
tokens encoded: under 10 billion. Estimated output tokens generated:
under 5 million.

## Roadmap
See [`ROADMAP.md`](ROADMAP.md) for details.

### STT Dictation Application Landscape 2026 

There are several AI-powered dictation applications available today, ranging from commercial products such as Wispr Flow and Superwhisper to a rapidly growing ecosystem of open-source alternatives. Despite sharing the basic goal of converting speech into text, these applications differ substantially in their features, architectures, and design priorities. The feature space extends well beyond transcription accuracy, encompassing local and cloud inference, real-time streaming, LLM-assisted editing, custom prompts, contextual awareness, vocabulary management, and application integration. No single solution appears to cover this entire spectrum equally well, and most bundle recording, recognition, postprocessing, and text insertion into relatively self-contained workflows. Meanwhile, seemingly minor usability features—such as preserving clipboard contents, maintaining keyboard focus, or pausing and resuming recordings—can remain unresolved even in mature applications. Combined with the rapid evolution of speech recognition models and inference technologies, this creates an ecosystem that is both highly innovative and fragmented, with considerable room for improvements in reliability, configurability, modularity, and interoperability.

STT-Flow takes a different approach, emphasizing **fine-grained configurability, immediate control, and architectural flexibility**. Rather than imposing a fixed dictation workflow, it exposes choices at nearly every stage of the process, from low-level audio capture to transcription, LLM postprocessing, and text insertion. Even recording parameters such as pre-roll and post-capture windows are adjustable. Many behaviors can also be changed instantly through hotkeys: users can enable or disable LLM cleanup and transcript history, switch processing prompts, alternate between push-to-talk and toggle recording, or pause and resume an active recording and even pause the hotkey detecotor itself. Text delivery is similarly flexible, supporting clipboard-based insertion, direct typing, or manual pasting, with alternative implementations for keyboard and hotkey handling, including native methods and Python-based libraries. Underlying these capabilities is a client-server architecture that separates the lightweight desktop application from speech recognition and processing, allowing the two components to operate on different machines and providing a foundation for alternative clients and integrations. The central philosophy is straightforward: **make the common workflows convenient without unnecessarily restricting how users can configure or extend them.**

### Comparison

STT-Flow is a relatively young project — it already has a substantial
feature set, but many of the applications listed here are more mature
and well-polished.  It was developed after reviewing the broader
dictation ecosystem.  No single application is ideal for every
situation, and many of the projects listed below are worth evaluating
on their own merits.  The goal of this section is to help users make
an informed choice, not to claim superiority.

The landscape includes both open-source and commercial applications,
each with different priorities:

**Open-source projects:** Amical, AuraScribe, Bolo, CapsWriter-Offline,
Dictus, FluidVoice, FreeFlow, Ghost Pepper, Handy, Hex, hyprwhspr,
macparakeet, Muesli, OpenLess, OpenSuperWhisper, OpenWhispr, OSTT, SayIt, 
Sayso, SpeakoFlow, Vocalinux, VoiceFlow, VoiceInk, Voicetypr, Voquill, Voxtype,
Whisper Hotkey, Yap.

**Commercial applications:** Aqua Voice, Monologue, Spokenly,
Superwhisper, Typeless, Voicy, Willow Voice, Wispr Flow.

STT-Flow examines this landscape to identify standout features worth
learning from, as well as capabilities that appear to be missing across
the ecosystem entirely (audio/DSP calibration, mid-recording pause/resume, 
hotkey detection pause, iterative LLM refinement, aprompt calibration and management
system, and a client-server architecture with interchangeable backends,
among others). The project does not aim to replicate every feature found elsewhere,
but rather to offer a configurable, modular foundation that can adapt
to different workflows and transcription backends.
