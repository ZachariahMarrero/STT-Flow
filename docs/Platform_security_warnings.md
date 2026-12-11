# Platform Security Warnings

Pre-built binaries are not code-signed (the project doesn't yet have
signing certificates). As a result, Windows and macOS will show security
warnings when you first run them. This is expected — here's how to handle
it on each platform.

### Why no code signing?

Code signing certificates cost money and require annual renewal. For an
open-source project run by one person, it's not an immediate priority.
The project uses GitHub Actions to build and publish binaries
automatically — every release is compiled in a fresh, isolated virtual
machine, so the binary you download is exactly what was built from the
source code at that version.

You can optionally verify the binary using the SHA-256 checksums or
GitHub Artifact Attestations published with each release. See the
[Downloads section of the README](../README.md#verifying-downloads)
for instructions.

---

## Windows SmartScreen

When you double-click `stt-flow-x86_64-windows.exe`, Windows may show a
blue screen that says:

> **Windows protected your PC**
>
> Microsoft Defender SmartScreen prevented an unrecognized app from
> starting. Running this app might put your PC at risk.

This happens because the `.exe` isn't signed with an Authenticode
certificate. To run anyway:

1. Click **"More info"** (a blue link near the bottom).
2. A button appears that says **"Run anyway"** — click it.
3. The app will start.

This warning appears only the first time you run it.

---

## macOS Gatekeeper

When you double-click `stt-flow.app` for the first time, macOS will block
it because the binary isn't signed. There are two ways to fix this:

**Method A — Terminal (quick, no password needed):**
```bash
xattr -dr com.apple.quarantine /Applications/stt-flow.app
```
After this, double-click to open normally.

**Method B — System Settings (point-and-click, may ask for admin password):**
1. Double-click `stt-flow.app`. A dialog says it can't be opened.
2. Click the **question mark** (?) button in the top-right corner.
3. Click **"Open Privacy & Security settings for me"** .
4. Scroll down. Click **"Open Anyway"** next to `stt-flow.app`.
5. Enter your admin password when prompted, then double-click the app again.

This only needs to be done once. After that, the app opens normally.

See [Apple's Gatekeeper support page](https://support.apple.com/guide/security/gatekeeper-and-runtime-protection-sec5599b66df/web)
for more detail.

---

## Linux

Linux does not have a similar warning. If you downloaded a `.tar.gz`,
extract it and mark the binary as executable:

```bash
tar -xzf stt-flow-x86_64-linux.tar.gz
chmod +x stt-flow
./stt-flow
```

Or use your file manager's "Extract" option, then right-click the
extracted file → Properties → Permissions → "Allow executing as a
program."
