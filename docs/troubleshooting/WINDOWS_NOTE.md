# Windows Users — Running the Setup & Compile Scripts

These scripts (`.sh` files) are **bash shell scripts** — they won't run directly in Command Prompt (`cmd.exe`) or PowerShell.

## `.bat` vs `.sh`

| | `.bat` / `.cmd` | `.sh` |
|---|---|---|
| **Shell** | Windows Command Prompt | Bourne-compatible shell (bash, zsh, etc.) |
| **Platform** | Windows only | Linux, macOS, Windows (via Git Bash, WSL, etc.) |
| **Why not `.bat`?** | Batch is limited — no functions, no arrays, painful string handling. The setup and compile logic is too complex for batch. |

## Recommended: Install Git Bash

[Git for Windows](https://git-scm.com/downloads/win) includes **Git Bash** — a minimal bash environment that runs on Windows. It gives you a Unix-like terminal with bash, `grep`, `sed`, `curl`, and other tools these scripts rely on.

1. Download from https://git-scm.com/downloads/win
2. Run the installer (defaults are fine)
3. Right-click any folder → **Git Bash Here** (or find "Git Bash" in the Start menu)
4. Navigate to the project folder and run:

```bash
./scripts/setup.sh
./scripts/compile.sh
```

### Basic Git Bash navigation

Git Bash uses Unix-style commands. Here are the essentials:

| Command | What it does |
|---|---|
| `pwd` | Print current folder path |
| `ls` | List files and folders |
| `ls -a` | List everything (including hidden files) |
| `cd folder` | Move into `folder` |
| `cd ..` | Move up one folder |
| `cd ~` | Go to your home folder |
| `cd /c/Users/YourName` | Go to a Windows path (drive letters become `/c/`, `/d/`, etc.) |

**Tip:** press **Tab** to auto-complete folder names — type the first few letters then hit Tab.

For a short walkthrough: [Git Bash navigation tutorial](https://carpentry.library.ucsb.edu/2022-01-12-ucsb-gitbash/02-filedir/)

## Don't use WSL

If you have [WSL](https://learn.microsoft.com/en-us/windows/wsl/install) (Windows Subsystem for Linux) installed, **don't use it** for this project. WSL can't detect or intercept global hotkeys on the Windows side — that's a fundamental kernel-level limitation. And any binary compiled inside WSL will be a Linux executable, not a Windows one, so it won't run outside of WSL either. Always use Git Bash (or run directly from Windows).
