# macOS Users — First-Run Steps

## Gatekeeper quarantine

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

## Executable permissions

If `.sh` files are not executable, that can also be an artifact of how
the files were downloaded. Make them executable with:

```bash
# For example, the run.sh script.
chmod +x run.sh
```

## Accessibility permission (temporary)

The hotkey system uses Quartz event taps, which require Accessibility access. Currently the compiled app launches via Terminal, so you need to grant **Accessibility** permission to **Terminal.app** (System Settings → Privacy & Security → Accessibility).

This is a temporary workaround — the planned GUI will embed the event tap directly, removing the Terminal dependency.
