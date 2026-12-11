import asyncio
import logging
import os
import sys
import tempfile
import time
from pathlib import Path

import onnx_asr
import onnxruntime as ort
from fastapi import FastAPI, File, UploadFile, HTTPException
from huggingface_hub import list_repo_files, snapshot_download

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")
logger = logging.getLogger("onnx-parakeet")

_REPO = "istupakov/parakeet-tdt-0.6b-v3-onnx"
# Only download the int8 quantized files + support files.
# Skips the fp32 encoder (encoder-model.onnx + 2.3 GB encoder-model.onnx.data).
_REQUIRED_PATTERNS = [
    "*.int8.onnx",
    "nemo128.onnx",
    "vocab.txt",
    "config.json",
    "README.md",
    ".gitattributes",
]

MODEL_DIR = Path(os.environ.get("MODEL_DIR", Path(__file__).resolve().parent.parent / "model"))

if not list(MODEL_DIR.glob("*.onnx")):
    logger.info("Downloading model (int8 quantized) to %s ...", MODEL_DIR)
    snapshot_download(_REPO, local_dir=str(MODEL_DIR), allow_patterns=_REQUIRED_PATTERNS)
    found = list(MODEL_DIR.glob("*.onnx"))
    if not found:
        available = list_repo_files(_REPO)
        logger.error(
            "No .onnx files found after download. The model repo may have changed.\n"
            "  Inspected: %s\n"
            "  Configured patterns: %s\n"
            "  Available files:\n    %s",
            _REPO, _REQUIRED_PATTERNS, "\n    ".join(available),
        )
        raise RuntimeError(
            "Model download failed — no .onnx files matched. "
            "Check the log for available files and update patterns in main.py."
        )
    logger.info("Model downloaded (%d .onnx files)", len(found))

app = FastAPI(title="ONNX Parakeet STT (CPU)")

_model = None
_model_lock = asyncio.Lock()
_last_used = 0
# How many seconds of inactivity before the model is unloaded from memory.
# Set to 0 to keep the model loaded indefinitely (never offload).
IDLE_TIMEOUT = int(os.environ.get("IDLE_TIMEOUT", "300"))


def _create_session():
    sess_opts = ort.SessionOptions()
    if os.environ.get("ORT_DISABLE_ARENA"):
        sess_opts.enable_cpu_mem_arena = False
        logger.info("CPU memory arena disabled (ORT_DISABLE_ARENA set)")

    providers = ["CPUExecutionProvider"]

    if sys.platform == "darwin" and not os.environ.get("ORT_DISABLE_COREML"):
        cache_dir = MODEL_DIR / ".coreml_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        try:
            import onnxruntime as _check_ort
            if "CoreMLExecutionProvider" in _check_ort.get_available_providers():
                providers = [
                    ("CoreMLExecutionProvider", {
                        "ModelFormat": "MLProgram",
                        "MLComputeUnits": "ALL",
                        "ModelCacheDirectory": str(cache_dir),
                    }),
                    "CPUExecutionProvider",
                ]
                logger.info("CoreML execution provider enabled (cache: %s)", cache_dir)
            else:
                logger.info("CoreML not available in this ONNX Runtime build, using CPU")
        except Exception:
            logger.info("CoreML init failed, using CPU", exc_info=True)

    return onnx_asr.load_model(
        "nemo-parakeet-tdt-0.6b-v3",
        str(MODEL_DIR),
        quantization="int8",
        providers=providers,
        sess_options=sess_opts,
    )


async def get_model():
    global _model, _last_used
    async with _model_lock:
        if _model is None:
            logger.info("Loading model ...")
            _model = await asyncio.to_thread(_create_session)
            logger.info("Model loaded")
        _last_used = time.time()
        return _model


async def unload_if_idle():
    global _model, _last_used
    if IDLE_TIMEOUT == 0:
        logger.info("IDLE_TIMEOUT=0 — model will never be unloaded")
        return
    while True:
        await asyncio.sleep(10)
        if _model is not None and time.time() - _last_used > IDLE_TIMEOUT:
            logger.info("Idle timeout (%ss) reached — unloading model", IDLE_TIMEOUT)
            _model = None


@app.on_event("startup")
async def startup():
    logger.info("Server started  (PID %d)  model=%s", os.getpid(), MODEL_DIR)
    asyncio.create_task(unload_if_idle())


@app.get("/health")
async def health():
    return {"status": "ok", "model": "parakeet-tdt-0.6b-v3", "provider": "CPU"}


@app.post("/transcribe")
async def transcribe(audio: UploadFile = File(...)):
    global _last_used
    data = await audio.read()
    if len(data) < 4096:
        return {"text": ""}

    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    try:
        tmp.write(data)
        tmp.flush()
        tmp.close()
        model = await get_model()
        result = model.recognize(tmp.name)
        text = result if isinstance(result, str) else (result.get("text", "") if isinstance(result, dict) else str(result))
        _last_used = time.time()
        return {"text": text.strip()}
    except Exception as e:
        logger.error("Transcription failed: %s", e)
        raise HTTPException(500, str(e))
    finally:
        os.unlink(tmp.name)