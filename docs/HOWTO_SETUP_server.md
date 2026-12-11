# Speech Transciption Server Setup Guide — STT-Flow

## Overview

STT-Flow has two parts:

- **Server** — runs the speech-to-text model and serves a `/transcribe`
  endpoint.
- **Client** — listens for a hotkey, records audio, sends it to the STT
server, and pastes the transcription at your cursor. 
See `HOWTO_SETUP_client.md` for client setup instructions.

## STT Transcription Service

The client needs an STT server running to transcribe audio — use any server
you want. Two options are included in `stt_servers/`

You can also point the client at any HTTP-based STT endpoint by changing
`stt_url` in config.json — no need to use these servers at all. If your
server returns a different JSON format, see
[`docs/HOWTO_response_format.md`](docs/HOWTO_response_format.md)
for how to configure the response field.

## Server options

### Containerized (recommend for long-term)
<div style="padding-left: 2em">The server and all its dependencies run
inside a container, isolated from the rest of your system. This means:

- **Nothing gets installed on your host.** The ML libraries, Python packages,
  and any system-level dependencies are kept inside the container. When you
  delete the container, everything goes with it — no leftover files or
  packages to track down.
- **Switching servers is the same workflow.** Other STT models are distributed
  as Docker images. Once Docker is set up, trying a different server means
  pointing at a different image — same commands, no dependency conflicts,
  easy cleanup.

This is the recommended path. ML dependencies are notoriously version-sensitive,
and Docker keeps that complexity walled off so it doesn't spread across your
system.</div>

### Host process (recommended for quick start)
<div style="padding-left: 2em">The server runs as a regular Python process.
The server included in this project runs on CPU only, so no GPU or system-level
ML dependencies like CUDA are needed. This makes the host path the fastest way
to get up and running if you just want to try the client out.

Note: when installed on the host, you manage the environment yourself.
Typically, for a host Python installation, a virtual environment is the
recommended approach — it keeps a project's Python packages separate from
other Python environments on your machine. `uv` is a tool for creating and 
managing virtual environments.

This approach works well if you're developing the server further or already
have the ML stack set up on your host.

One thing to keep in mind: although a virtual environment isolates Python
packages across projects, some ML dependencies require system-level
installation (CUDA, cuDNN, etc.). These live outside the virtual environment,
so deleting it won't clean them up — they need to be removed manually.

Also, you can install multiple versions of these system-level toolkits side by 
side, butmaking sure your environment picks up the correct one for each project
is often more complicated than it sounds. </div>

---

## A. Containerized installation

### Prerequisites

#### Windows (WSL2)

1. **Create the WSL config file first** — before installing a distro, create
   `%USERPROFILE%\.wslconfig` to set resource limits. WSL defaults to a 1 TB
   virtual disk that grows but never shrinks, which can silently fill your
   drive. If the real drive runs out of space, wsl will crash and not start again.
   It is recoverable but it's very unpleasant. Best to create a cap while setting up:

   ```ini
   [wsl2]
   memory=4GB            # RAM limit for the WSL VM
   defaultVhdSize=400GB  # Max virtual disk size (default is 1 TB)
   ```

   Settings apply after shutting down WSL and restarting. Wait about 8
   seconds after `wsl --shutdown` before reopening your terminal — the VM
   needs a moment to fully stop.

   ```powershell
   wsl --shutdown
   # Wait 8+ seconds, then reopen your WSL terminal
   ```

   > **Important**: `defaultVhdSize` only caps the **maximum** size the VHD
   > can grow to — it does **not** shrink an existing disk that's already
   > larger than the limit. If your VHD is already over the limit, you'll
   > need to compact it or recreate the distro. To check current disk usage
   > inside WSL: `df -h /`.

   If you already have a WSL distro, create this file, then run
   `wsl --shutdown` and restart — the limits apply on next boot.

2. Install WSL2 and a distro (Ubuntu recommended):
   ```bash
   wsl --install
   ```

3. Install Docker inside WSL2 (Ubuntu/Debian):
   ```bash
   curl -fsSL https://get.docker.com | sudo sh
   sudo usermod -aG docker $USER
   newgrp docker
   ```
4. If you have an NVIDIA GPU, install the driver on **Windows** (not inside
   WSL) — it's shared automatically. The driver enables the operating system 
   to control the GPU. 
   
   Then inside WSL, check:
   ```bash
   nvidia-smi
   ```

#### Linux (native)

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER
newgrp docker
```

#### macOS

Docker on macOS doesn't support GPU passthrough (NVIDIA or Metal), so the
STT server will run on CPU. This is slower but with a small model will still be faster than real time.

```bash
brew install docker
```

### GPU support (optional)

If you have an NVIDIA GPU and want GPU-accelerated transcription inside Docker,
install the NVIDIA Container Toolkit:

```bash
# After Docker is installed
distribution=$(. /etc/os-release;echo $ID$VERSION_ID)
curl -s -L https://nvidia.github.io/nvidia-docker/gpgkey | sudo apt-key add -
curl -s -L https://nvidia.github.io/nvidia-docker/$distribution/nvidia-docker.list | \
  sudo tee /etc/apt/sources.list.d/nvidia-docker.list
sudo apt-get update
sudo apt-get install -y nvidia-container-toolkit
sudo systemctl restart docker
```

Test with:

```bash
docker run --rm --gpus all nvidia/cuda:12.0-base nvidia-smi
```

Without an NVIDIA GPU, the server falls back to CPU automatically (slower but
functional).

*Note: macOS Metal GPUs are not currently supported in Docker. If you want
accelerated inference on macOS, you'll need to run the STT model natively
outside Docker.*

### Starting the server

#### Docker Compose (recommended)

```bash
docker compose up -d
```

This builds and starts the parakeet server. The first run downloads the
~1.2 GB model. Subsequent runs reuse the cached copy.

Check it's running:

```bash
curl http://127.0.0.1:8050/health
```

#### Docker CLI (alternative)

```bash
# Build the image
cd stt_servers/parakeet-onnx-server-cpu
docker build -t stt-parakeet .

# Run with GPU (if available — drop --gpus for CPU-only)
docker run -d --name stt-parakeet \
  --gpus all \
  -p 8050:8050 \
  stt-parakeet

# CPU-only version
docker run -d --name stt-parakeet \
  -p 8050:8050 \
  stt-parakeet
```

## B. Host installation

Run the server natively — needed for macOS Metal acceleration or if you
prefer to avoid Docker.

```bash
cd stt_servers/parakeet-onnx-server-cpu
bash setup_host.sh   # installs dependencies
bash run.sh          # starts the server
```

See `stt_servers/parakeet-onnx-server-cpu/README.md` for details.

---

## C. Included Servers
### parakeet-onnx-server-cpu (recommended for most users)

Uses **parakeet-tdt-0.6b-v3-onnx** via ONNX Runtime. Runs on CPU only.
~1.5 GB RAM. No GPU needed.

**Docker:**
```bash
cd stt_servers/parakeet-onnx-server-cpu
docker compose up -d
```

**Host process (no Docker):**
```bash
cd stt_servers/parakeet-onnx-server-cpu
./setup_host.sh        # creates venv, downloads model (~2.5 GB)
./run.sh               # starts uvicorn on port 8050
```

The model auto-downloads on first run. The server unloads the model after
5 minutes of inactivity to free memory.

---

### parakeet-cuda

Uses **parakeet-tdt-0.6b-v2** with NeMo ASR + PyTorch. GPU-enabled with
CUDA — runs on NVIDIA GPUs, but also runs on CPU (compatible with Mac
when on CPU). The model is not quantized and does not cover as many
languages as the v3 model.  This server offers higher-throughput and
exposes more model internals. It includes a functional `/transcribe`
endpoint but is well suited for other types of inference tasks and
experimentation. In addition to `/transcribe`, it exposes endpoints for
beam search, attention window adjustment, streaming
modes, and progressive/chunked transcription.

**Docker:**
```bash
cd stt_servers/parakeet-cuda
docker compose up -d
```

**Host process (no Docker):**
```bash
cd stt_servers/parakeet-cuda
./setup_host.sh        # creates venv, installs NeMo + PyTorch
# then run:
uvicorn app.main:app --host 0.0.0.0 --port 8050
```

The model (~1.2 GB) downloads on first inference. Additional endpoints
include `/set_attention_window`, `/set_streaming_mode`, `/set_offline_mode`,
`/transcribe_streaming`, `/transcribe_buffered`, `/transcribe_progressive`,
and `/transcribe_chunked`.

---

## D. Docker management (disk space)

Docker images, containers, and build cache can eat up disk space.
Here are some commands to check and clean up:

```bash
# Check disk usage
docker system df

# Check image sizes
docker images

# List running containers
docker ps

# List all containers (including stopped)
docker ps -a

# Remove a specific container
docker rm stt-parakeet

# Remove a specific image
docker rmi stt-parakeet

# Remove unused containers, images, and networks (safe)
docker system prune

# Also remove build cache (use after rebuilding)
docker builder prune

# Remove everything unused including images not referenced
# (use with caution — deletes cached base images too)
docker system prune -a
```

---

## E. Troubleshooting

**`nvidia-smi` not found in WSL2:**
Install the NVIDIA driver on Windows, not inside WSL. Restart WSL with
`wsl --shutdown` then reopen your terminal.

**Docker can't find the GPU:**
Run `docker run --rm --gpus all nvidia/cuda:12.0-base nvidia-smi` to test.
If it fails, you may need to install `nvidia-container-toolkit` (step 2) or
your system doesn't have a usable NVIDIA GPU.

**STT server won't start — out of memory:**
The cuda enabled server needs ~4 GB RAM for the model weights and inference overhead.
Use `nvidia-smi` to see which cards are detected, their capacity, and current utilization. 

**No speech detected:**
Check your mic level. Run with `--verbose` to see debug output. The audio
may be too short or too quiet.
