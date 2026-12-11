## Summary
It is possible for the client to type out garbled transcriptions
even though your audio was transcribed correctly.  This behavior
depends on the application you are typing into. 
For example, typing into Windows notepad vs slack. 

If you experience this while using the `type_text` methods, you can
adjust either or both the batch size or delay between characters. 

## Background

On Windows, the client can paste text by injecting keystrokes via
`SendInput` with `KEYEVENTF_UNICODE` (`type_text` method). This is the
default clipboard-free paste method when `"clipboard_free": true`.

Most applications handle this without issue. However, some applications —
notably Windows Notepad — can struggle with rapid synthetic keyboard
input, dropping or repeating characters.

This is not a bug in the injection code. Notepad uses different text
processing than most applications, and its handling of high-speed
synthetic events is less robust. Slack, browsers, terminals, and most
other editors work fine.

## Config keys

If you encounter garbled text in a specific application, two config keys
control the pacing of typed characters:

| Key | Default | Description |
|---|---|---|
| `type_text_batch_size` | `1024` | Characters per batch before a pause. Lower = slower. |
| `type_text_batch_delay` | `0.0` | Seconds to pause between batches. |

Example for Notepad compatibility:

```bash
./run.sh --set type_text_batch_size 4
./run.sh --set type_text_batch_delay 0.01
```

## Alternatives

If pacing doesn't help, switch to a clipboard-based paste method:

```bash
./run.sh --set clipboard_free false
```

This copies the text to clipboard and pastes with Ctrl+V, which bypasses
character-by-character injection entirely.

Requires the `clip_paste` extras: `./scripts/setup.sh clip_paste`
