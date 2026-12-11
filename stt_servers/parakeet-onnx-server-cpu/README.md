# Parakeet ONNX STT Server (CPU)

A FastAPI server that runs the **parakeet-tdt-0.6b-v3** speech-to-text model
using ONNX Runtime. No GPU required.

- Model is **quantized to 8-bit** — runs near real-time on most modern CPUs.
- At 8-bit precision the model can sometimes miss words or make them up.
  A common artifact: it tends to hallucinate **"Yeah."** or **"Mm-hmm."**
  when no speech was actually detected.
- Model files (~1.2 GB) auto-download from Hugging Face on first run.

## Model idle timeout

The model is unloaded after **5 minutes** of inactivity to free memory.

| Env variable | Default | Description |
|-------------|---------|-------------|
| `IDLE_TIMEOUT` | `300` | Seconds before unloading the model. Set to `0` to keep it loaded forever. |

```bash
# Keep model loaded for 10 minutes
IDLE_TIMEOUT=600 docker compose up -d

# Never unload the model
IDLE_TIMEOUT=0 docker compose up -d

# When running directly on the host (no Docker):
IDLE_TIMEOUT=600 ./run.sh
# or
export IDLE_TIMEOUT=600
./run.sh
```

## Quick start

```bash
docker compose up -d
```

Or run directly on the host:

```bash
./setup_host.sh   # creates venv, installs deps
./run.sh          # starts on port 8050
```

The server listens on `http://127.0.0.1:8050`.

- `GET /health` — health check
- `POST /transcribe` — send a WAV file, get text back
