# ROADMAP

Planned features and improvements, grouped by theme and ordered
approximately by priority.

---
## Short-term (next few steps)

### Code Cleanup
A lof of interfaces have become overloaded and files are cluttered. 
The plan is remove globals, extract common utilities, and organize into smaller modules.

### Streaming STT (WebSocket)
*Send audio chunks as they're recorded, get partial transcripts back.*

- WebSocket backend alongside the existing HTTP backend

### Configurable hotkeys (F6–F10)
*Let users rebind the control keys instead of hardcoding F6–F10.*

- Config keys for each action (toggle listener, toggle mode, cycle prompts, etc.)

### GUI mode / system tray
*Optional GUI window or system tray icon instead of terminal-only.*

- Tkinter window with hotkey legend and close button
- System tray icon (pystray, no Pillow needed)
- Show/hide window from tray
- Green/red icon for STT/LLM connectivity status

### Assistant response prefix
*Prime the LLM with a prefix in the assistant message, then strip it from
the output.*

- Helps small LLMs rewrite better.
- `assistant_prefix` field in prompt profile
- Sent as assistant message before user message
- Stripped from response before pasting

--- 
## Medium-term 

### Audio preprocessing plugin and calibration
*Record known sentences, measure WER, tune DSP to maximize accuracy.*

The user reads a few known sentences aloud. The app tries different
preprocessing chains (gain, noise gate, EQ, compression, etc.) and measures
which produces the lowest word error rate against the ground truth. The
winning preprocessor is recorded for easy reuse.  

- Ground-truth sentences the user reads aloud
- DSP parameter sweep (noise reduction, gain, EQ, VAD, etc.)
- WER calculation against STT output
- Per-microphone, model, person profile caching

### LLM auto-reviewer & scoring
*Rate each LLM rewrite on multiple dimensions, track aggregate stats per
prompt, and compare versions.*

- Optional review pass after LLM cleanup (separate reviewer LLM call)
- Multi-dimension scoring (grammar, fidelity, conciseness, tone)
- Scores saved to history metadata
- Per-prompt aggregate stats (mean, median, std dev, percentiles)
- Prompt versioning (v1/v2/... directories, metadata points to current)
- Replay/benchmark CLI to compare prompt versions against historical data

### Iterative Refinement
*Refine an LLM rewrite by speaking follow-up instructions — no re-recording.*
- The goal is to both faciliate using smaller LLMs that can generate quickly 
  but do so poorly and also to incrmentally adjust a transcript in multiple rewrite passes
- F11 or similar to trigger a correction pass
- Stateless and rolling rewrite modes
- Bounded instruction recording (speak your correction)

### Two-process architecture
*Split into a persistent hotkey listener and an on-demand main process.*

- Tiny listener (~1-2 MB) always runs
- Main process starts on hotkey press, exits after paste
- Configurable warm timeout (reuse process if hotkey pressed again soon)
- Saves memory during idle periods

### LLM-assisted prompt creation
*Describe what you want in plain language; the LLM generates the prompt
files for you.*

- `--generate-prompt` CLI command
- Uses configured LLM to create system.txt, user_prompt.txt, params
- User reviews/edits with existing tools

---

## Longer-term

### Audio calibration sweep automation
*Automatically find the optimal preprocessing chain without manual
trial-and-error.*

- Runs multiple DSP configs against the calibration sentences
- Reports WER for each variant
- Saves the best-performing config

### Rewrite calibration suite
*Benchmark and compare prompt profiles against a labeled dataset.*

- Recorded sample utterances with ground-truth rewrites
- Score each prompt version against the dataset
- Regression detection (did a prompt change improve or hurt accuracy?)
