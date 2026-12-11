# Client Setup Guide — STT-Flow

STT-Flow has two parts:

- **Server** — runs the speech-to-text model. Serves a `/transcribe`
  endpoint. Can run as a Docker container or as a native Python process.
  See `HOWTO_SETUP_server.md` for server setup instructions.
- **Client** — listens for a hotkey, records audio, sends it to the STT
  server, and pastes the transcription at your cursor.

## Installation 
The `scripts/setup.sh` is a script designed to handle as much of
the setup automatically as possible — platform detection
dependency installation, and etc.

**macOS — Gatekeeper quarantine**

If you download the project through a browser (e.g. as a ZIP of the repo),
macOS may mark the extracted files with a quarantine flag. When the
quarantine flag is set, Gatekeeper will block the scripts from running.

If you used `git clone` instead, a normal git clone does not trigger the
quarantine flag, so no action should be needed.

To check whether any files in the project are currently quarantined, run
this from the project root:

```bash
xattr -lr . | grep -B 1 'com.apple.quarantine'
```

If any lines are printed, quarantine is active. Clear it with:

```bash
xattr -dr com.apple.quarantine .
```

**Executable permissions**

If `.sh` files are not executable (e.g. `scripts/setup.sh`), that can also
be an artifact of how the files were downloaded. Make them executable with:

```bash
chmod +x scripts/setup.sh
```
## A. Running the client

The client can run from a Python environment or as a compiled standalone
binary. See `HOWTO_COMPILE.md` for detailed build instructions.

### A1. Run from Python (no compilation)

```bash
./scripts/setup.sh                         # creates venv-stt-flow, installs deps
./run.sh                                   # run the client

# Or activate the venv directly:
#   source venv-stt-flow/bin/activate      (macOS / Linux)
#   venv-stt-flow\Scripts\activate          (Windows)
#   stt-flow                                (then)
```

For better performance, compile the C audio speedups:

```bash
./scripts/compile.sh --c-speedups-only     # build speedups only
./run.sh                                   # run with speedups enabled
```

### A2. Compile a standalone binary

See `HOWTO_COMPILE.md` for detailed compilation instructions. Briefly:

```bash
./scripts/compile.sh          # builds speedups + Nuitka onefile binary
./stt-flow.exe      # (Windows) or ./stt-flow (Linux) or stt-flow.app (macOS)
```

**macOS note:** the compiled app is launched via Terminal currently, so grant
**Accessibility** permission to Terminal.app (System Settings → Privacy &
Security → Accessibility) for hotkeys to work.

### A3. Pre-built binary

If a pre-built binary is available for your platform, download it and run
directly — no setup needed.

---

## B. Configure and run

```bash
# List your microphones
./run.sh --list-devices

# Set the correct mic
./run.sh --set device_name "<mic name>"

# Start the client
./run.sh
```

See `--help-config` for all available settings.

On first run, if no hotkey is configured, you'll be prompted to press one.
To change it later, use `--set-hotkey`.

Other useful commands:

| Flag | Description |
|------|-------------|
| `--show-config` | Print current config. |
| `--set KEY VALUE` | Change a config value. |
| `--set-env KEY VALUE` | Set an env var in `.env`. |
| `--set-hotkey` | Interactively detect and set the hotkey. |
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
| `--verbose` / `-v` | Enable debug logging. |

## STT Transcription Service

The client needs an STT server running to transcribe audio — use any server
you want. Two options are included in `stt_servers/`

You can also point the client at any HTTP-based STT endpoint by changing
`stt_url` in config.json — no need to use these servers at all. If your
server returns a different JSON format, see
[`docs/HOWTO_response_format.md`](docs/HOWTO_response_format.md)
for how to configure the response field.
