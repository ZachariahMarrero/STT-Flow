# Docker on WSL2 — model storage performance

## The issue

When running Docker via WSL2 on Windows, bind-mounting a path from the
Windows filesystem (e.g., `C:\Users\...`) into a container is slow.
The cross-filesystem boundary uses the 9P protocol, which caps I/O at
roughly 400 MB/s — far slower than native Linux ext4 access inside WSL2.

For our STT server, the model files (~640 MB for the int8 quantized
variant) are read on every server start. Additionally, the server
**unloads the model after 5 minutes of inactivity** to free RAM —
so the model is re-read from disk on the next request after an idle
period. If the model directory is bind-mounted from a Windows path,
every reload is throttled through the slow 9P bridge.

## The fix

Store the model files on the **WSL2 filesystem**, not the Windows
filesystem. Two ways to do this:

### Option 1: Docker volume (recommended)

```yaml
services:
  parakeet:
    image: stt-parakeet
    volumes:
      - stt-model:/app/model   # ← Docker volume, not a bind mount

volumes:
  stt-model:
```

Docker volumes live inside the WSL2 VM's virtual disk and use native
Linux I/O. No 9P penalty.

### Option 2: Clone into WSL2

If you're running the server from a checkout inside WSL2 (not from
`/mnt/c/...`), the model directory will be on the WSL2 filesystem
automatically. Just make sure your project directory is inside the
WSL2 home (e.g., `~/stt-flow`) and not on the Windows drive.

## Checking what you're using

Run this inside WSL2 to see where your project lives:

```bash
df -h .   # Shows the filesystem mount point
```

If it shows `/dev/sdX` (ext4), you're on the WSL2 filesystem — fast.
If it shows a path under `/mnt/c/`, you're on the Windows side — slow.
