# Beginner's Guide

This guide is for anyone who just wants to download a pre-built binary
and get STT-Flow working, without worrying about technical details. If you're comfortable
with terminals and Git, the README quick start is probably enough — this
document spells everything out step by step.

> **Windows users:** If you're also new to the command line, Git, or
> programming tools in general, start with
> [`HOWTO_FROM_SCRATCH_WINDOWS.md`](HOWTO_FROM_SCRATCH_WINDOWS.md) first.
> It covers installing Git Bash, what a terminal is, and how to type
> commands — everything this guide assumes you know.

---

## What you need

STT-Flow has two parts that run at the same time:

- **A server** — does the actual speech-to-text work. This can run on your
  machine or on another computer on your network.
- **The client** — what you downloaded. Listens for your hotkey, records
  audio, sends it to the server, and types the transcription at your cursor.

You need both running. The server setup is covered at the end of this guide.

---

## Step 1: Download the right file

Go to the [Downloads](https://github.com/ZachariahMarrero/STT-Flow/releases/latest)
page and pick the file for your computer:

| If you have this… | Download this… |
|---|---|
| Windows on a normal laptop/desktop | [`stt-flow-x86_64-windows.exe`](https://github.com/ZachariahMarrero/STT-Flow/releases/latest/download/stt-flow-x86_64-windows.exe) |
| Mac with Apple silicon (M-series) | [`stt-flow-arm64-macos.dmg`](https://github.com/ZachariahMarrero/STT-Flow/releases/latest/download/stt-flow-arm64-macos.dmg) |
| Linux on x86_64 (most PCs) | [`stt-flow-x86_64-linux.tar.gz`](https://github.com/ZachariahMarrero/STT-Flow/releases/latest/download/stt-flow-x86_64-linux.tar.gz) |
| Linux on ARM64 (Raspberry Pi, etc.) | [`stt-flow-aarch64-linux.tar.gz`](https://github.com/ZachariahMarrero/STT-Flow/releases/latest/download/stt-flow-aarch64-linux.tar.gz) |
| Mac with Intel processor | Not currently built — run from source instead |
| Windows on ARM (Surface Pro X, etc.) | No pre-built binary — see note below |

Not sure what processor you have?
- **Windows:** Press Windows key, type "About", open "About your PC" —
  look for "System type".
- **Mac:** Click the Apple menu → "About This Mac" — look for "Chip".

---

## Step 2: Start the app

### On Windows

**Double-click to run:**
1. Open your Downloads folder.
2. Find `stt-flow-x86_64-windows.exe` and double-click it.
3. A blue screen will appear saying "Windows protected your PC" — this is
   expected as of October 2026. See "SmartScreen warning" below to get past it.
4. After you click "Run anyway," a black terminal window opens. This is the
   app running — leave it open while you dictate.
5. You'll be asked to press a key combination for your hotkey and pick your
   microphone. See "First launch" below.

**SmartScreen warning:** Windows shows this blue screen because the `.exe`
hasn't been signed with a code signing certificate (those cost money and
aren't part of this project's release pipeline yet). The text says:
"Windows protected your PC — Microsoft Defender SmartScreen prevented an
unrecognized app from starting. Running this app might put your PC at risk."

To bypass it:
1. Click **"More info"** (a blue link near the bottom of that screen).
2. A button appears that says **"Run anyway"** — click it.
3. The app will now start.

**Run from a terminal (if you prefer):**
1. Press Windows key, type "cmd", press Enter.
2. Type `cd Downloads` and press Enter.
3. Type `stt-flow-x86_64-windows.exe --help` and press Enter to see options.
4. Or just `stt-flow-x86_64-windows.exe` to start the app.

**Make it launchable from anywhere (optional):**
Add the folder to your PATH so you can just type `stt-flow` from any
terminal:

1. Move `stt-flow-x86_64-windows.exe` to a folder like
   `C:\Users\YourName\bin\` (create it if needed).
2. Press Windows key, type "env", and open **"Edit environment variables"** .
3. Under **User variables**, find and select **Path**, then click **Edit**.
4. Click **New** and add the full path to the folder (e.g., `C:\Users\YourName\bin`).
5. Click **OK** all the way, then open a new terminal and type `stt-flow`.

### On macOS

**Install from DMG:**
1. Open your Downloads folder.
2. Find `stt-flow-arm64-macos.dmg` and double-click it. A window opens
   with the `stt-flow.app` icon and an Applications folder shortcut.
3. Drag `stt-flow.app` onto the Applications folder shortcut. This copies
   it to your Applications folder.

**Gatekeeper (why it happens):** Apple requires apps to be signed with a
paid Developer ID certificate. This project doesn't have one yet, so macOS
will block the app the first time. There are two ways to fix it:

**Method A — Quick fix (Terminal, no password needed):**
```bash
xattr -dr com.apple.quarantine /Applications/stt-flow.app
```
After this, double-click to open normally.

**Method B — Point-and-click (System Settings, may ask for admin password):**
1. Double-click `stt-flow.app`. A dialog says it can't be opened.
2. Click the **question mark** (?) button in the top-right corner.
3. Click **"Open Privacy & Security settings for me"** .
4. Scroll down. Click **"Open Anyway"** next to `stt-flow.app`.
5. Enter your admin password when prompted, then double-click the app again.

**CLI access (important):** This app doesn't have a graphical settings
window yet. To change settings (hotkey, microphone, etc.), you need to
launch it from the terminal with flags like `--set` or `--show-config`.
Double-clicking just starts the app — it won't let you configure anything.

To make this easy, create a symlink so you can type `stt-flow` from
any terminal:
```bash
ln -s /Applications/stt-flow.app/Contents/MacOS/stt-flow-bin /usr/local/bin/stt-flow
```
Now you can open a terminal and run `stt-flow --help` to see everything
you can do, or `stt-flow --set hotkey "<ctrl>+<space>"` to change a
setting. Just `stt-flow` starts the app the same as double-clicking.

### On Linux

**Double-click to run (most desktops):**
1. Open your file manager and go to your Downloads folder.
2. Find `stt-flow-x86_64-linux.tar.gz` and right-click it.
3. Select "Extract Here" (or whatever your file manager calls it).
4. An `stt-flow` file will appear.
5. Right-click it, select "Properties" or "Permissions," and check "Allow
   executing as a program."
6. Double-click it and select "Run" or "Execute."

**Run from a terminal (easier):**
1. Open a terminal (Ctrl+Alt+T on most systems).
2. Type:
   ```bash
   cd ~/Downloads
   tar -xzf stt-flow-x86_64-linux.tar.gz
   ./stt-flow --help
   ```
3. The `--help` flag shows all available options. Omit it to start the app.

---

## Step 3: First launch (hotkey and microphone)

The first time you run STT-Flow, it will ask you two things:

**1. Set a hotkey.** Press the key combination you want to use for
dictation. For example, hold down the Control key and the Space bar at the
same time, then release. That becomes your "push to dictate" key.

> If you're not sure what to pick, `<ctrl>+<space>` (hold Control, press
> Space) is a good default that doesn't conflict with most apps.

**2. Pick your microphone.** A list of your available microphones will be
shown. Type the number of the one you want to use and press Enter.

Once both are set, STT-Flow is ready. Press your hotkey anywhere to start
dictating. Press it again (or release, depending on your mode) to stop and
paste the transcription.

---

## Changing settings later

The examples below use `./stt-flow` — this assumes you're in the folder
where the binary is (e.g., your Downloads folder). If you created the
symlink on macOS (`/usr/local/bin/stt-flow`), you can just type
`stt-flow` from anywhere instead.

To see every setting and its current value:
```bash
./stt-flow --show-config
```

To change a setting:
```bash
./stt-flow --set setting_name new_value
```

For example:
```bash
./stt-flow --set hotkey "<ctrl>+<shift>+space"
```

For a full list of available commands and flags:
```bash
./stt-flow --help
```

---

## Starting the STT server

The client needs a server to transcribe audio. You have two options:

**Option A — Run directly on your machine (easiest, no Docker needed):**

If you cloned the repo, the ONNX CPU server is in the `stt_servers/` folder:

```bash
cd stt_servers/parakeet-onnx-server-cpu
./setup_host.sh      # one-time setup (creates environment, downloads model)
./run.sh             # starts the server
```

The first run downloads a ~640 MB model, then the server starts on
`http://127.0.0.1:8050`. Leave the terminal window open while you dictate.

**Option B — Docker (if you already have Docker installed):**

```bash
docker run -d -p 8050:8050 parakeet-onnx-server-cpu
```

See [`docs/HOWTO_SETUP_server.md`](HOWTO_SETUP_server.md) for more details
and other options (CUDA, cloud APIs, etc.).

---

## Quick reference

| What to do | Command / action |
|---|---|
| Start the app | Double-click the downloaded file |
| See all options | `./stt-flow --help` |
| See current settings | `./stt-flow --show-config` |
| Change a setting | `./stt-flow --set key value` |
| List microphones | `./stt-flow --list-devices` |
| Stop the app | Close the terminal window, or press Ctrl+C |
| Run from source instead | See `README.md` → "Run from source" |
| Need the basics (Windows) | See `HOWTO_FROM_SCRATCH_WINDOWS.md` |
