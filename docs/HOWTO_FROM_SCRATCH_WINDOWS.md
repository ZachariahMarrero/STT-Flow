# Beginner's Guide — Windows from Zero

This guide is for Windows users who are new to the command line, Git, and
programming tools. If you already know how to use a terminal and clone a repo,
you probably don't need this — skip to the other HOWTO documents instead.

We'll go step by step with no assumed knowledge.

---

## 1. What is Git?

Git is a tool that developers use to track changes to their code. It's like a
save system for folders — you can see every change ever made, who made it,
and go back to any previous version if something breaks.

In practice, you don't need to understand most of that right now. All you need
to know is:

- Git lets you **download** (clone) a project from the internet to your computer.
- Git also lets you **update** (pull) it later when new changes are available.

We'll clone the project in step 4.

---

## 2. Install Git for Windows (includes Git Bash)

Go to https://git-scm.com/downloads/win and download the installer.

Run the installer. The defaults are fine — just keep clicking "Next" until
it finishes. You do not need to change any settings.

Once it's done, you'll have two new things on your computer:

- **Git Bash** — a program that looks like a black terminal window. It lets
  you type commands to navigate files and run scripts.
- **Git** itself — the tool that downloads code. Git Bash includes this, so
  you don't need to install anything extra.

To test it worked:
1. Press the **Windows key** on your keyboard.
2. Type **Git Bash** and press Enter.
3. A black window should open with a prompt that looks something like
   `username@computer MINGW64 ~`.

If you see that black window, you're ready for the next step. If you got an
error, try restarting your computer and then check again.

---

## 3. What is a "terminal"? What is a "command"?

The black window you just opened is called a **terminal** (or command line).
Instead of clicking icons with a mouse, you type instructions.

For example:
- `ls` means "list the files in this folder"
- `pwd` means "print where I am right now" (show the folder path)
- `cd something` means "change directory" — move into a folder called `something`

Don't memorize these. We'll use them as we go.

Tips for typing commands:
- **Press Enter** after every command to run it.
- **Press Tab** to auto-complete folder names — type the first few letters
  then hit Tab. For example, type `cd Dow` then press Tab — it should fill
  in `cd Downloads/` automatically.
- If something looks wrong, press **Ctrl+C** (hold Control, press C) to
  cancel whatever is happening and get back to the prompt.

---

## 4. Clone the project ("clone" = download to your computer)

People often store projects on a website called **GitHub**. Our project is
at:

    https://github.com/ZachariahMarrero/STT-Flow

"Cloning" means downloading the entire project folder to your computer so you
can use it.

In Git Bash, type the following command and press Enter:

```bash
git clone https://github.com/ZachariahMarrero/STT-Flow
```

Wait for it to finish. You'll see text scrolling by — that's normal. When
it's done, you'll see a message like `Receiving objects: 100%` and the
prompt will come back.

What just happened:
- Git created a folder called `STT-Flow` in whatever folder your terminal
  was pointing at.
- Inside that folder are all the project files.

---

## 5. Navigate to the project

Now let's move into that folder. In Git Bash, type:

```bash
cd STT-Flow
```

If you're not sure what folder you're in, type `pwd` and press Enter — it
will show the full path.

To see the files inside the project, type:

```bash
ls
```

You should see a list of files and folders: `config.json`, `docs/`,
`scripts/`, `run.sh`, etc.

---

## 6. What is a script? What is `.sh`?

Files that end in `.sh` are **shell scripts** — text files that contain
commands that run automatically, one after another. They're like a recipe:
you run the script, and it does the work for you.

To run a `.sh` script in Git Bash, you type:

```bash
./script-name.sh
```

The `./` means "look in the current folder." Don't worry about the details
— just remember this pattern.

**Important:** These scripts will NOT run in Command Prompt or PowerShell.
Always use Git Bash.

---

## 7. Run the setup script

The project includes a script called `scripts/setup.sh` that installs
everything the project needs to run.

In Git Bash (make sure you're in the `STT-Flow` folder — type `pwd` to check),
type:

```bash
./scripts/setup.sh
```

Press Enter and wait. This might take a few minutes the first time — it's
downloading and installing Python packages.

---

## 8. Run the project

After setup finishes, you can run the project with:

```bash
./run.sh
```

The project will start. If it needs any configuration (like setting up a
hotkey), it will ask you.

To stop the project at any time, press **Ctrl+C** in the Git Bash window.

---

## Where to go next

- **I need a transcription server:** See `docs/HOWTO_SETUP_server.md`
- **I need to configure the client:** See `docs/HOWTO_SETUP_client.md`
- **Something isn't working:** Check `docs/troubleshooting/` — there are
  notes for Windows-specific issues.

---

## Quick reference: Common Git Bash commands

| Command | What it does |
|---------|-------------|
| `pwd` | Show the current folder path |
| `ls` | List files in the current folder |
| `cd folder-name` | Move into `folder-name` |
| `cd ..` | Move up one folder (to the parent) |
| `cd ~` | Go to your home folder |
| `cd /c/Users/YourName` | Go to a Windows path (use `/c/` for C: drive) |
| `./script.sh` | Run `script.sh` in the current folder |
| **Tab** | Auto-complete folder or file names |
| **Ctrl+C** | Cancel the current command |
| **↑ / ↓** | Scroll through previously typed commands |

### Windows paths in Git Bash

Windows drive letters become folders starting with `/`:
- `C:\Users\Alice` → `/c/Users/Alice`
- `D:\Projects` → `/d/Projects`

To get to your Desktop from Git Bash:

```bash
cd ~/Desktop
```
