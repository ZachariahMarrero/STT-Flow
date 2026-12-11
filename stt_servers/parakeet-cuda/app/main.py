import logging
import warnings

# Suppress NVIDIA telemetry before any NeMo import triggers it.
logging.getLogger("nv_one_logger").setLevel(logging.ERROR)
logging.getLogger("nemo_logger").setLevel(logging.ERROR)

# Suppress LSTM contiguous-memory warning (CuDNN limitation with BF16 weights)
warnings.filterwarnings("ignore", message="RNN module weights are not part of single contiguous chunk")

import os
import json
import subprocess
import time
import asyncio
import threading
from pathlib import Path
from fastapi import FastAPI, UploadFile, File, Form, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
import nemo.collections.asr as nemo_asr
import tempfile
import torch
import gc
import numpy as np
from omegaconf import OmegaConf
from nemo.collections.asr.parts.utils.streaming_utils import CacheAwareStreamingAudioBuffer

app = FastAPI()

# -------------------------------
# Configurable model state holder
# -------------------------------


# """⚙️ MAES overview

# Parakeet’s TDT (Token-Duration Transducer) models predict not only symbols but also how long each symbol lasts (its duration in frames).
# However, since the RNNT decoder emits tokens asynchronously, the raw durations may not align perfectly with the true acoustic timing.
# MAES refines that mapping post-hoc — it’s basically a beam search over possible duration expansions that maximize consistency between the acoustic encoder output and the predicted token durations.

# So these config parameters control how aggressive and how many passes that refinement does.

# 🔢 Parameters
# Parameter	Meaning	Typical Range	Effect
# maes_num_steps	Number of refinement iterations the decoder runs during adaptive expansion.	1–5	Higher = more accurate token/word timestamps, slower decoding.
# maes_prefix_alpha	Weighting coefficient for the prefix path probability.	~1.0	Keeps earlier alignments stable between iterations; usually left at 1.
# maes_expansion_gamma	Expansion factor controlling how far each duration hypothesis can grow during each step.	~2–3	Larger = wider search window (can fix big timing drifts but costs speed).
# maes_expansion_beta	Secondary scaling term used to control how strongly later expansions depend on previous step’s uncertainty.	~1–2	Adjusts aggressiveness of later refinement passes.
# 🧠 Intuitive picture

# Think of MAES as a small dynamic search loop that:

# Starts from the model’s initial token-to-frame mapping.

# Expands or contracts the mapping up to gamma × previous_length.

# Weighs each candidate by confidence (prefix alpha).

# Repeats up to num_steps times, gradually stabilizing durations.

# So:

# Increasing num_steps = more accuracy, slower.

# Increasing gamma or beta = more flexible, possibly noisier.

# alpha=1 means don’t penalize early prefix consistency."""

class ModelWrapper:
    def __init__(self):
        self.model = None
        self.timestamps_enabled = os.environ.get("TIMESTAMPS", "1") == "1"
        self.preserve_alignments = os.environ.get("PRESERVE_ALIGNMENTS", "") == "1"
        self.preserve_token_confidence = os.environ.get("PRESERVE_TOKEN_CONFIDENCE", "") == "1"
        self.preserve_word_confidence = os.environ.get("PRESERVE_WORD_CONFIDENCE", "") == "1"
        win_left = int(os.environ.get("ATTN_LEFT", "128"))
        win_right = int(os.environ.get("ATTN_RIGHT", "128"))
        self.attention_window = [win_left, win_right]
        self.confidence_cfg = {
            # "preserve_frame_confidence": False,
            # "preserve_alignments": True,
            "preserve_token_confidence": self.preserve_token_confidence,
            "preserve_word_confidence": self.preserve_word_confidence,
            "exclude_blank": True,
            "aggregation": "min",  # `mean`, `min`, `max`, `prod`
            "tdt_include_duration": True, #False,
            "method_cfg": {
                "name": "entropy",
                "entropy_type": "tsallis",
                "alpha": 0.33,
                "entropy_norm": "exp"
            }
        }
        # same MAES defaults NVIDIA uses for RNNT beam config :contentReference[oaicite:2]{index=2}
        self.maes_cfg = {
                   "maes_num_steps": int(os.environ.get("MAES_STEPS", "2")),
                   "maes_prefix_alpha": float(os.environ.get("MAES_ALPHA", "1")),
                   "maes_expansion_gamma": float(os.environ.get("MAES_GAMMA", "2.3")),
                   "maes_expansion_beta": float(os.environ.get("MAES_BETA", "2")),
                   }
        # GPU device selection
        raw_dev = os.environ.get("GPU_DEVICE", "all")
        raw_pol = os.environ.get("GPU_POLICY", "mostfree")
        self._random_device = raw_pol == "random"
        if raw_dev == "all":
            self._device_pool = None
        else:
            self._device_pool = [int(i) for i in raw_dev.split(",") if i.strip().isdigit()]
        self._device_index = None
        self._device = None
        # Idle offloading config (env overrides)
        self._offload_gpu_idle = float(os.environ.get("OFFLOAD_GPU_IDLE", "300"))
        self._offload_cpu_idle = float(os.environ.get("OFFLOAD_CPU_IDLE", "600"))
        self._offload_skip_cpu = os.environ.get("OFFLOAD_SKIP_CPU", "") == "1"
        self._allow_cpu = os.environ.get("ALLOW_CPU_INFERENCE", "1") == "1"
        self._use_cuda_graphs = os.environ.get("CUDA_GRAPHS", "1") == "1"
        self._last_used = 0.0
        self._location = "disk"  # "disk" → "cpu" → "gpu"
        self._select_device()

    def _check_vram(self):
        """Check if there's enough GPU memory via nvidia-smi. Returns True if GPU is usable."""
        if not torch.cuda.is_available():
            return False
        min_vram = int(os.environ.get("MIN_VRAM_GB", "6"))
        need = min_vram * 1_000_000_000
        if self._device_index is None:
            self._select_device()
        dev = self._device_index if self._device_index is not None else 0
        try:
            out = subprocess.check_output(
                ["nvidia-smi", f"--id={dev}",
                 "--query-gpu=memory.free,memory.total",
                 "--format=csv,noheader,nounits"],
                timeout=15, text=True,
            )
            parts = out.strip().split(", ")
            free = int(parts[0]) * 1_000_000
            total = int(parts[1]) * 1_000_000
        except Exception:
            print("  [debug] nvidia-smi failed, falling back to torch.cuda", flush=True)
            free, total = torch.cuda.mem_get_info(dev)
        print(f"  [debug] MIN_VRAM_GB={min_vram} free={free/1e9:.2f}GB total={total/1e9:.2f}GB need={need/1e9:.2f}GB  device={dev}", flush=True)
        if free < need:
            if not self._allow_cpu:
                raise RuntimeError(
                    f"Not enough GPU memory ({free/1e9:.1f} GB free, need {min_vram} GB). "
                    "Set ALLOW_CPU_INFERENCE=1 to fall back to CPU, "
                    "or reduce MIN_VRAM_GB."
                )
            print(f"  WARNING: GPU memory low ({free/1e9:.1f} GB free, need {min_vram} GB) — using CPU", flush=True)
            return False
        return True

    def _select_device(self):
        """Pick a GPU from the allowed pool. Sets self._device_index."""
        import random as _random
        count = torch.cuda.device_count()
        allowed = self._device_pool if self._device_pool is not None else list(range(count))
        allowed = [i for i in allowed if 0 <= i < count]
        if not allowed:
            self._device_index = None
            return
        min_vram = int(os.environ.get("MIN_VRAM_GB", "6"))
        need = min_vram * 1_000_000_000
        qualifying = []
        for i in allowed:
            free = subprocess.check_output(
                ["nvidia-smi", f"--id={i}", "--query-gpu=memory.free",
                 "--format=csv,noheader,nounits"],
                timeout=15, text=True,
            ).strip()
            free_bytes = int(free) * 1_000_000
            if free_bytes >= need:
                qualifying.append(i)
        if not qualifying:
            qualifying = allowed
        if self._random_device:
            idx = _random.choice(qualifying)
        else:
            idx = qualifying[0]  # best of the qualifying set (sorted by nvidia-smi order)
            # actually pick the one with most free
            idx = max(qualifying, key=lambda i: int(
                subprocess.check_output(
                    ["nvidia-smi", f"--id={i}", "--query-gpu=memory.free",
                     "--format=csv,noheader,nounits"],
                    timeout=15, text=True,
                ).strip()
            ) * 1_000_000)
        self._device_index = idx
        self._device = torch.device(f"cuda:{idx}")
        print(f"  selected GPU {idx}", flush=True)

    def _ensure_gpu(self):
        """Move model from CPU to GPU if VRAM allows."""
        if not self._check_vram():
            return False
        if self._device is None:
            self._select_device()
        self.model = self.model.to(self._device)
        return True

    def load_model(self, map_location=None):
        print("", flush=True)
        print("  loading model", flush=True)
        print("  ─── model config ───", flush=True)
        for k, v in self.confidence_cfg.items():
            if isinstance(v, dict):
                print(f"    {k}:", flush=True)
                for sk, sv in v.items():
                    print(f"      {sk}: {sv}", flush=True)
            else:
                print(f"    {k}: {v}", flush=True)
        print(f"    preserve_alignments: {self.preserve_alignments}", flush=True)
        print(f"    cuda_graphs: {self._use_cuda_graphs}", flush=True)
        print("  ─────────────────────", flush=True)
        # Suppress verbose NeMo logging
        for name in ("nemo", "Nemo", "NeMo", "omegaconf", "pytorch_lightning"):
            logging.getLogger(name).setLevel(logging.ERROR)
        # NeMo can override child loggers at init — blanket suppress all
        for key in list(logging.root.manager.loggerDict.keys()):
            if any(k in key.lower() for k in ("nemo", "omegaconf", "lightning", "nv_one")):
                logging.getLogger(key).setLevel(logging.ERROR)
        # Load pretrained model
        model_cache = os.path.expanduser("~/.cache/huggingface/hub/models--nvidia--parakeet-tdt-0.6b-v2")
        blobs = os.path.join(model_cache, "blobs")
        cached = os.path.isdir(blobs) and len(os.listdir(blobs)) > 0
        if not cached:
            print("  downloading model (first run — ~1.2 GB, may take a few minutes)...", flush=True)
        else:
            print("  loading model from cache...", flush=True)
        if os.environ.get("MODEL_DTYPE", "") == "bfloat16":
            from lightning.fabric import Fabric
            bf16_path = os.path.expanduser(
                "~/.cache/huggingface/hub/parakeet-tdt-0.6b-v2-bf16.nemo"
            )
            if not os.path.isfile(bf16_path):
                print("  BF16 checkpoint not found, falling back to FP32", flush=True)
                self.model = nemo_asr.models.ASRModel.from_pretrained(
                    model_name="nvidia/parakeet-tdt-0.6b-v2",
                    map_location=map_location,
                )
            else:
                fabric = Fabric(accelerator="cuda", devices=1, precision="bf16-true")
                with fabric.init_module():
                    self.model = nemo_asr.models.ASRModel.restore_from(
                        bf16_path, map_location=self._device or torch.device("cuda:0"),
                    )
                self.model = self.model.bfloat16().eval()
                for layer in self.model.encoder.layers:
                    layer.self_attn.to(dtype=torch.bfloat16)
                for module in self.model.modules():
                    if isinstance(module, torch.nn.LSTM):
                        module.flatten_parameters()
                # Fix encoder-to-joint dtype mismatch: encoder outputs FP32, joint weights BF16
                def _cast_joint_input(module, inputs):
                    x = inputs[0]
                    if x.dtype != module.weight.dtype:
                        x = x.to(dtype=module.weight.dtype)
                    return (x, *inputs[1:])
                self.model.joint.enc.register_forward_pre_hook(_cast_joint_input)
                fp32 = [(n, p.shape) for n, p in self.model.named_parameters() if p.dtype != torch.bfloat16]
                if fp32:
                    for n, s in fp32:
                        print(f"  WARNING: {n} still {s}", flush=True)
                else:
                    print(f"  loaded BF16 model via Fabric+restore_from", flush=True)
        else:
            # from lightning.fabric import Fabric
            # fp32_path = os.path.expanduser(
            #     "~/.cache/huggingface/hub/models--nvidia--parakeet-tdt-0.6b-v2"
            #     "/snapshots/ae9ad07059c7c739ffaf932226a8fe64ae2620b0/parakeet-tdt-0.6b-v2.nemo"
            # )
            # fabric = Fabric(accelerator="cuda", devices=1)
            # with fabric.init_module():
            #     self.model = nemo_asr.models.ASRModel.restore_from(
            #         fp32_path, map_location=model_wrapper._device or torch.device("cuda:0"),
            #     )
            # self.model = self.model.eval()
            # print(f"  loaded FP32 model via Fabric+restore_from", flush=True)
            # print(f"  model dtype: {next(self.model.parameters()).dtype}", flush=True)
            # Old loading path (slower):
            self.model = nemo_asr.models.ASRModel.from_pretrained(
                model_name="nvidia/parakeet-tdt-0.6b-v2",
                map_location=map_location if map_location is not None else self._device,
            )
        # Suppress training-only dataloader warnings
        try:
            self.model.cfg.dataloader.pretokenize = False
        except Exception:
            pass
        # Apply local attention
        self.model.change_attention_model(
            self_attention_model="rel_pos_local_attn",
            att_context_size=self.attention_window
        )
        # Suppress remaining telemetry loggers created during model load
        logging.getLogger("nv_one_logger").setLevel(logging.ERROR)
        # Build decoding config
        decoding_cfg = OmegaConf.create({
            "compute_timestamps": self.timestamps_enabled,
            "word_timestamps": self.timestamps_enabled,
            "include_duration": self.timestamps_enabled,
            "preserve_frame_confidence": self.preserve_token_confidence,
            "preserve_alignments": self.preserve_alignments,
            "include_token_probs": self.preserve_token_confidence,
            "compute_langs": False,
            "greedy": {"use_cuda_graph_decoder": self._use_cuda_graphs},
            "confidence_cfg": self.confidence_cfg,
            **self.maes_cfg
        })
        self.model.change_decoding_strategy(decoding_cfg=decoding_cfg)
        # Final suppression pass — catches loggers created during init
        for key in list(logging.root.manager.loggerDict.keys()):
            if any(k in key.lower() for k in ("nv_one", "one_logger", "telemetry")):
                logging.getLogger(key).setLevel(logging.ERROR)
        print("  model loaded", flush=True)

    def get_model(self):
        """Return the model, loading or restoring from offload if needed."""
        now = time.time()
        if self.model is None and self._location == "disk":
            print("  restoring model from disk...", flush=True)
            use_gpu = self._check_vram()
            device = None if use_gpu else torch.device("cpu")
            self.load_model(map_location=device)
            self._location = "gpu" if use_gpu else "cpu"
        elif self._location == "cpu":
            print("  restoring model from CPU RAM...", flush=True)
            if torch.cuda.is_available():
                if self._ensure_gpu():
                    self._location = "gpu"
                else:
                    self._location = "cpu"
            else:
                self._location = "cpu"
        elif self._location == "gpu":
            pass
        # Ensure LSTM weights are contiguous after any device/dtype change
        for module in self.model.modules():
            if isinstance(module, torch.nn.LSTM):
                module.flatten_parameters()
        # Defer offload check until after this request completes
        self._last_used = now
        return self.model

    def done(self):
        """Call after each request to allow idle offload to trigger."""
        self._offload()

    def _offload(self):
        with _model_lock:
            self._offload_unlocked()

    def _offload_unlocked(self):
        now = time.time()
        elapsed = now - self._last_used
        if self._offload_gpu_idle <= 0:
            return
        if self._location == "gpu" and elapsed >= self._offload_gpu_idle:
            if self._offload_skip_cpu:
                print(f"  offloading model (idle {elapsed:.0f}s) — GPU to disk", flush=True)
                del self.model
                self.model = None
                self._location = "disk"
                torch.cuda.empty_cache()
                gc.collect()
            else:
                print(f"  offloading model (idle {elapsed:.0f}s) — GPU to CPU", flush=True)
                self.model = self.model.to("cpu")
                self._location = "cpu"
                torch.cuda.empty_cache()
        if self._location == "cpu" and self._offload_cpu_idle > 0 and elapsed >= self._offload_gpu_idle + self._offload_cpu_idle:
            print(f"  offloading model (idle {elapsed:.0f}s) — CPU to disk", flush=True)
            del self.model
            self.model = None
            self._location = "disk"
            gc.collect()

    def _start_offload_thread(self):
        """Background thread checking idle time at the shortest timer interval."""
        def _loop():
            while True:
                timers = [t for t in (self._offload_gpu_idle, self._offload_cpu_idle) if t > 0]
                interval = min(timers) / 2 if timers else 60
                time.sleep(interval)
                try:
                    self._offload()
                except Exception:
                    pass
        t = threading.Thread(target=_loop, daemon=True)
        t.start()

model_wrapper = ModelWrapper()
model_wrapper._start_offload_thread()

### The following are endpoints to update/override the global model config. 
#===========================================================================
# -------------------------------
# Attention window control
# -------------------------------
class AttentionConfig(BaseModel):
    left_window: int
    right_window: int

@app.post("/set_attention_window")
async def set_attention_window(config: AttentionConfig):
    model_wrapper.attention_window = [config.left_window, config.right_window]
    model_wrapper.get_model().change_attention_model(
        self_attention_model="rel_pos_local_attn",
        att_context_size=model_wrapper.attention_window
    )
    return {
        "message": f"Attention window updated: left={config.left_window}, right={config.right_window}"
    }

# -------------------------------
# Timestamp mode toggle
# -------------------------------
class TimestampConfig(BaseModel):
    enabled: bool

@app.post("/set_timestamps_enabled")
async def set_timestamps_enabled(config: TimestampConfig):
    model_wrapper.timestamps_enabled = config.enabled
    _apply_decoding_config(timestamps=config.enabled)
    return {
        "message": f"Timestamps {'enabled' if config.enabled else 'disabled'}."
    }


class OffloadConfig(BaseModel):
    offload_gpu_idle: float | None = None
    offload_cpu_idle: float | None = None
    offload_skip_cpu: bool | None = None

@app.post("/set_offload_config")
async def set_offload_config(config: OffloadConfig):
    if config.offload_gpu_idle is not None:
        model_wrapper._offload_gpu_idle = config.offload_gpu_idle
    if config.offload_cpu_idle is not None:
        model_wrapper._offload_cpu_idle = config.offload_cpu_idle
    if config.offload_skip_cpu is not None:
        model_wrapper._offload_skip_cpu = config.offload_skip_cpu
    return {"message": "Offload config updated"}

#===========================================================================

@app.on_event("startup")
def warm_up_model():
    model_wrapper.get_model()


@app.post("/transcribe_beam")
async def transcribe_beam(
    file: UploadFile = File(...),
    beam_size: int = 4,
):
    # Save upload to a temp file
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        audio_bytes = await file.read()
        tmp.write(audio_bytes)
        tmp_path = tmp.name

    with _model_lock:
        orig_strat = model_wrapper.get_model().cfg.decoding.strategy
        _apply_decoding_config(strategy="beam", beam_size=beam_size)
        try:
            with torch.inference_mode(), \
                 torch.autocast(device_type="cuda", dtype=torch.bfloat16):
                hyps = model_wrapper.get_model().transcribe(
                    [tmp_path], timestamps=True,
                )
        finally:
            _apply_decoding_config(strategy=orig_strat)

    os.remove(tmp_path)
    model_wrapper.done()

    hyp = hyps[0]

    resp = {
        "decoder": "beam",
        "beam_size": beam_size,
        "text": hyp.text,
        "score": float(hyp.score),
        "token_confidence": [float(c) for c in (hyp.token_confidence or [])],
        "timestamps": {
            "word": hyp.timestamp.get("word", []) if hyp.timestamp else [],
            "segment": hyp.timestamp.get("segment", []) if hyp.timestamp else [],
        },
    }

    return resp

# -------------------------------
# Transcription endpoint (offline, single-pass)
def _apply_decoding_config(
    timestamps: bool | None = None,
    preserve_alignments: bool | None = None,
    preserve_token_confidence: bool | None = None,
    preserve_word_confidence: bool | None = None,
    strategy: str | None = None,
    beam_size: int | None = None,
):
    cfg = model_wrapper.get_model().cfg.decoding
    overlay = {}
    if timestamps is not None:
        overlay["compute_timestamps"] = timestamps
        overlay["word_timestamps"] = timestamps
        overlay["include_duration"] = timestamps
    if preserve_alignments is not None:
        overlay["preserve_alignments"] = preserve_alignments
    if preserve_token_confidence is not None:
        overlay["preserve_frame_confidence"] = preserve_token_confidence
        overlay["include_token_probs"] = preserve_token_confidence
        cfg.confidence_cfg.preserve_token_confidence = preserve_token_confidence
    if preserve_word_confidence is not None:
        cfg.confidence_cfg.preserve_word_confidence = preserve_word_confidence
    if strategy is not None:
        overlay["strategy"] = strategy
        if beam_size is not None:
            OmegaConf.update(cfg, "beam.beam_size", beam_size, force_add=True)
            for k, v in model_wrapper.maes_cfg.items():
                OmegaConf.update(cfg, f"beam.{k}", v, force_add=True)
            OmegaConf.update(cfg, "beam.score_norm", True, force_add=True)
            OmegaConf.update(cfg, "beam.return_best_hypothesis", True, force_add=True)
            OmegaConf.update(cfg, "beam.softmax_temperature", 1.0, force_add=True)
    if overlay:
        cfg = OmegaConf.merge(cfg, OmegaConf.create(overlay))
    model_wrapper.get_model().change_decoding_strategy(decoding_cfg=cfg)

# -------------------------------
@app.post("/transcribe")
async def transcribe(
    audio: UploadFile = File(...),
    timestamps: bool = False,
    preserve_alignments: bool | None = None,
    preserve_token_confidence: bool | None = None,
    preserve_word_confidence: bool | None = None,
):
    """Offline single-pass transcription.  Encodes + decodes the full
    audio in one call.  Highest quality, highest peak VRAM.  Best for
    files up to ~1 hour on an 8 GB GPU.

    Set ``timestamps=true`` to get word-level timing in the response.
    ``preserve_*`` params override the global setting for this request only.
    """
    data = await audio.read()
    if len(data) < 4096:
        return {"text": ""}

    with tempfile.NamedTemporaryFile(suffix=".wav") as tmp:
        tmp.write(data)
        tmp.flush()

        def _run_transcribe():
            with _model_lock:
                needs_ts = timestamps or model_wrapper.timestamps_enabled
                orig_ts = model_wrapper.timestamps_enabled
                orig_align = model_wrapper.preserve_alignments
                orig_tc = model_wrapper.preserve_token_confidence
                orig_wc = model_wrapper.preserve_word_confidence
                orig_strat = model_wrapper.get_model().cfg.decoding.strategy
                overrides = {}
                if timestamps != orig_ts:
                    model_wrapper.timestamps_enabled = timestamps
                    overrides["timestamps"] = timestamps
                if preserve_alignments is not None and preserve_alignments != orig_align:
                    overrides["preserve_alignments"] = preserve_alignments
                if preserve_token_confidence is not None and preserve_token_confidence != orig_tc:
                    model_wrapper.preserve_token_confidence = preserve_token_confidence
                    overrides["preserve_token_confidence"] = preserve_token_confidence
                if preserve_word_confidence is not None and preserve_word_confidence != orig_wc:
                    model_wrapper.preserve_word_confidence = preserve_word_confidence
                    overrides["preserve_word_confidence"] = preserve_word_confidence
                if orig_strat != "greedy_batch":
                    overrides["strategy"] = "greedy_batch"
                if overrides:
                    _apply_decoding_config(**overrides)
                try:
                    with torch.inference_mode(), torch.autocast(device_type="cuda", dtype=torch.bfloat16):
                        return model_wrapper.get_model().transcribe(
                            [tmp.name], timestamps=needs_ts
                        )[0]
                finally:
                    restore = {}
                    if timestamps != orig_ts:
                        model_wrapper.timestamps_enabled = orig_ts
                        restore["timestamps"] = orig_ts
                    if preserve_alignments is not None and preserve_alignments != orig_align:
                        restore["preserve_alignments"] = orig_align
                    if preserve_token_confidence is not None and preserve_token_confidence != orig_tc:
                        model_wrapper.preserve_token_confidence = orig_tc
                        restore["preserve_token_confidence"] = orig_tc
                    if preserve_word_confidence is not None and preserve_word_confidence != orig_wc:
                        model_wrapper.preserve_word_confidence = orig_wc
                        restore["preserve_word_confidence"] = orig_wc
                    if orig_strat != "greedy_batch":
                        restore["strategy"] = orig_strat
                    if restore:
                        _apply_decoding_config(**restore)
        output = await asyncio.to_thread(_run_transcribe)

    response = {"text": output.text}
    if (timestamps or model_wrapper.timestamps_enabled) and output.timestamp is not None:
        if isinstance(output.timestamp, dict):
            response["timestamps"] = {
                "char": output.timestamp.get("char", []),
                "word": output.timestamp.get("word", []),
                "segment": output.timestamp.get("segment", []),
            }
        elif isinstance(output.timestamp, list):
            response["timestamps"] = {"word": output.timestamp, "segment": []}

    if output.token_confidence is not None:
        response["token_confidence"] = [float(c) for c in output.token_confidence]
    if output.word_confidence is not None:
        response["word_confidence"] = [float(c) for c in output.word_confidence]

    model_wrapper.done()
    return response


def safe_tensor_to_float(x):
    """Recursively convert Tensors and nested structures into JSON-safe types."""
    # torch tensors -> float or list
    if isinstance(x, torch.Tensor):
        return x.item() if x.numel() == 1 else x.tolist()

    # sequences -> lists
    if isinstance(x, (list, tuple, set)):
        return [safe_tensor_to_float(v) for v in x]

    # dicts -> dicts
    if isinstance(x, dict):
        return {k: safe_tensor_to_float(v) for k, v in x.items()}

    # primitives -> as-is
    if isinstance(x, (str, int, float, bool)) or x is None:
        return x

    # simple objects -> dict of non-callable, non-private attributes
    if hasattr(x, "__dict__"):
        out = {}
        for k, v in vars(x).items():
            if k.startswith("_") or callable(v):
                continue
            out[k] = safe_tensor_to_float(v)
        return out

    # fallback: string representation
    return repr(x)


def serialize_hypothesis(hyp, mode="timestamps"):
    """
    mode = 'minimal'     → text only
    mode = 'timestamps'  → text + char/word/segment timing
    mode = 'full'        → + confidence + basic metadata
    mode = 'full_debug'  → everything we can reasonably serialize
    """
    data = {"text": hyp.text}

    # timestamps: available in all richer modes
    if hasattr(hyp, "timestamp") and isinstance(hyp.timestamp, dict):
        if mode in ("timestamps", "full", "full_debug"):
            data["timestamps"] = {
                k: safe_tensor_to_float(v)
                for k, v in hyp.timestamp.items()
                if k in ("char", "word", "segment")
            }

    # "full" – confidences + basic metadata
    if mode in ("full", "full_debug"):
        for key in ("frame_confidence", "token_confidence", "word_confidence"):
            if hasattr(hyp, key) and getattr(hyp, key) is not None:
                data[key] = safe_tensor_to_float(getattr(hyp, key))

        for key in ("score", "length"):
            if hasattr(hyp, key):
                data[key] = safe_tensor_to_float(getattr(hyp, key))

        # also include token durations and words in the normal "full"
        for key in ("token_duration", "words"):
            if hasattr(hyp, key) and getattr(hyp, key) is not None:
                data[key] = safe_tensor_to_float(getattr(hyp, key))

    # "full_debug" – dump all the other interesting internals too
    if mode == "full_debug":
        debug_fields = [
            "y_sequence",
            "alignments",
            "dec_state",
            "dec_out",
            "last_frame",
            "last_token",
            "lm_state",
            "lm_scores",
            "ngram_lm_state",
            "tokens",
            "y",
            "neural_type",
        ]

        for key in debug_fields:
            if hasattr(hyp, key):
                val = getattr(hyp, key)
                # Skip obviously-empty stuff to keep JSON from exploding *too* hard
                if val is None:
                    continue
                data[key] = safe_tensor_to_float(val)

    return data


def print_attrs(obj):
    for k in dir(obj):
        if not k.startswith("__"):
            try:
                v = getattr(obj, k)
                print(f"{k:30} ({type(v).__name__})", flush=True)
            except:
                pass


@app.post("/transcribe_detailed")
async def transcribe_full(audio: UploadFile = File(...), mode: str = Form("timestamps")):
    # Is untested in current model loading mechanism... the idea is to be able to dump internal model state. 
    # ...not needed for regular inferences... could be useful if doign additional processing on model states.
    # Save uploaded file to temp
    with tempfile.NamedTemporaryFile(delete=False, suffix=Path(audio.filename).suffix) as src_tmp:
        src_tmp.write(await audio.read())
        src_tmp.flush()
        src_path = src_tmp.name

    # Convert to WAV
    with tempfile.NamedTemporaryFile(delete=False, suffix=".wav") as wav_tmp:
        wav_path = wav_tmp.name

    cmd = [
        "ffmpeg", "-y", "-i", src_path,
        "-ac", "1", "-ar", "16000", "-vn",
        "-c:a", "pcm_s16le", wav_path
    ]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    os.remove(src_path)

    with _model_lock, torch.inference_mode(), \
         torch.autocast(device_type="cuda", dtype=torch.bfloat16):
        output = model_wrapper.get_model().transcribe([wav_path], timestamps=True)
        output = output[0]
        response = serialize_hypothesis(output, mode=mode)

    os.remove(wav_path)
    model_wrapper.done()
    return response


# -------------------------------
# Streaming mode management
# -------------------------------
#
# NeMo's cache-aware streaming pipeline (conformer_stream_step +
# CacheAwareStreamingAudioBuffer) works by chunking the audio and
# caching encoder states between chunks so no audio overlap is needed.
#
# However, for the parakeet-tdt model this produces poor transcription
# quality.  The reason:
#
#   The model was trained with rel_pos_local_attn (Longformer-style
#   sliding-window attention).  That kernel asserts q.size() == k.size()
#   and is incompatible with caching — the moment K gets longer than Q
#   (because cached past frames are prepended) the assertion fires.
#
#   To work around this we switch the encoder to rel_pos (Transformer-XL
#   style) which handles Q != K natively.  Weights are copied over, but
#   the positional-encoding mechanism is fundamentally different from
#   what the model was trained with, so the outputs drift.
#
#   Additionally, the RNNT decoder accumulates partial hypotheses across
#   chunks, and any encoder-side drift compounds, causing the tail of
#   long utterances to degrade significantly.
#
# Result: the endpoints below are structurally functional — they process
# audio in bounded-memory chunks with correct caching — but the WER is
# noticeably worse than offline inference.  For production use with this
# model, prefer the buffered overlap-chunk approach (see /transcribe_buffered).

# Snapshot of the original decoding config used at startup,
# preserved so we can restore it on set_offline_mode.
_offline_decoding_cfg = None


@app.on_event("startup")
def _capture_offline_cfg():
    global _offline_decoding_cfg
    _offline_decoding_cfg = OmegaConf.create(model_wrapper.get_model().cfg.decoding)
    # Disable timestamps in decoding globally (TDT dict format conflicts
    # with Hypothesis.merge_() used by stateful decoder across windows)
    _cfg = OmegaConf.create(_offline_decoding_cfg)
    _cfg.compute_timestamps = False
    _cfg.word_timestamps = False
    model_wrapper.get_model().change_decoding_strategy(decoding_cfg=_cfg)

@app.post("/set_streaming_mode")
async def set_streaming_mode(
    chunk_size: int = 50,
    shift_size: int = 50,
    left_chunks: int = 8,
    left_context: int = 128,
    right_context: int = 0,
):
    model = model_wrapper.model

    # Switch to rel_pos (Transformer-XL style) — supports Q != K for caching
    model.encoder.change_attention_model(
        self_attention_model="rel_pos",
        att_context_size=[left_context, right_context],
        device=next(model.parameters()).device,
    )

    # Disable timestamps in decoding — TDT returns timestamp as dict,
    # but NeMo's partial-hypothesis merge calls .extend() (list-only).
    decoding_cfg = OmegaConf.create(_offline_decoding_cfg)
    decoding_cfg.compute_timestamps = False
    decoding_cfg.word_timestamps = False
    decoding_cfg.preserve_alignments = False
    model.change_decoding_strategy(decoding_cfg=decoding_cfg)

    model.encoder.setup_streaming_params(
        chunk_size=chunk_size,
        shift_size=shift_size,
        left_chunks=left_chunks,
    )

    return {
        "message": "Switched to streaming mode",
        "attention": "rel_pos",
        "att_context_size": [left_context, right_context],
        "chunk_size": chunk_size,
        "shift_size": shift_size,
        "left_chunks": left_chunks,
        "timestamps": False,
    }

# This will revert the model to the default startup config. 
@app.post("/set_offline_mode")
async def set_offline_mode():
    model = model_wrapper.model

    model.encoder.change_attention_model(
        self_attention_model="rel_pos_local_attn",
        att_context_size=model_wrapper.attention_window,
        device=next(model.parameters()).device,
    )

    model.change_decoding_strategy(decoding_cfg=_offline_decoding_cfg)

    # Clear streaming config so future cache-aware buffer init fails fast
    model.encoder.streaming_cfg = None

    return {
        "message": "Switched to offline mode",
        "attention": "rel_pos_local_attn",
        "att_context_size": model_wrapper.attention_window,
    }


# -------------------------------
# Cache-aware streaming transcription
# -------------------------------
# ⚠ Quality warning — see the long note above under "Streaming mode
# management" for why this approach gives degraded WER with this model.
# Prefer /transcribe_buffered (overlapping chunks) instead.
# Highly recommended that you do not use this for inference. it's really only suitable for experimentation.

@app.post("/transcribe_streaming")
async def transcribe_streaming(
    audio: UploadFile = File(...),
    online_normalization: bool = False,
):
    model = model_wrapper.model

    with tempfile.NamedTemporaryFile(delete=False, suffix=".wav") as tmp:
        tmp.write(await audio.read())
        tmp_path = tmp.name

    streaming_buffer = CacheAwareStreamingAudioBuffer(
        model=model,
        online_normalization=online_normalization,
    )
    streaming_buffer.append_audio_file(tmp_path, stream_id=-1)

    batch_size = len(streaming_buffer.streams_length)

    cache_last_channel, cache_last_time, cache_last_channel_len = (
        model.encoder.get_initial_cache_state(batch_size=batch_size)
    )

    previous_hypotheses = None
    pred_out_stream = None

    for step_num, (chunk_audio, chunk_lengths) in enumerate(streaming_buffer):
        with torch.inference_mode():
            result = model.conformer_stream_step(
                processed_signal=chunk_audio,
                processed_signal_length=chunk_lengths,
                cache_last_channel=cache_last_channel,
                cache_last_time=cache_last_time,
                cache_last_channel_len=cache_last_channel_len,
                keep_all_outputs=streaming_buffer.is_buffer_empty(),
                previous_hypotheses=previous_hypotheses,
                previous_pred_out=pred_out_stream,
                drop_extra_pre_encoded=(
                    model.encoder.streaming_cfg.drop_extra_pre_encoded
                    if step_num != 0
                    else 0
                ),
                return_transcription=True,
            )
            (
                pred_out_stream,
                transcribed_texts,
                cache_last_channel,
                cache_last_time,
                cache_last_channel_len,
                previous_hypotheses,
            ) = result

    os.remove(tmp_path)

    if previous_hypotheses is not None and len(previous_hypotheses) > 0:
        text = previous_hypotheses[0].text
    else:
        text = ""

    return {"text": text, "streaming": True}


# -------------------------------
# Buffered streaming (overlapping chunks)
# -------------------------------
# main benefit is contant memory. the audio file is processed in chunks. but you still send the entire file in 1 request.  
@app.post("/transcribe_buffered")
async def transcribe_buffered(
    audio: UploadFile = File(...),
    chunk_sec: float = Form(30.0),
    overlap_sec: float = Form(5.0),
    timestamps: bool = Form(False),
):
    # Save uploaded audio
    with tempfile.NamedTemporaryFile(delete=False, suffix=Path(audio.filename).suffix) as src_tmp:
        src_tmp.write(await audio.read())
        src_path = src_tmp.name

    # Convert to 16kHz mono WAV
    with tempfile.NamedTemporaryFile(delete=False, suffix=".wav") as wav_tmp:
        wav_path = wav_tmp.name

    subprocess.run(
        ["ffmpeg", "-y", "-i", src_path, "-ac", "1", "-ar", "16000", "-vn", "-c:a", "pcm_s16le", wav_path],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True,
    )
    os.remove(src_path)

    # Load the full audio
    import scipy.io.wavfile
    sample_rate, samples = scipy.io.wavfile.read(wav_path)
    samples = samples.astype(np.float32) / 32768.0
    total_sec = len(samples) / sample_rate
    if total_sec <= chunk_sec:
        with _model_lock, torch.inference_mode(), \
             torch.autocast(device_type="cuda", dtype=torch.bfloat16):
            output = model_wrapper.get_model().transcribe([wav_path])[0]
        os.remove(wav_path)
        model_wrapper.done()
        return {"text": output.text, "chunks": 1, "buffered": True}

    chunk_samples = int(chunk_sec * sample_rate)
    overlap_samples = int(overlap_sec * sample_rate)
    stride_samples = chunk_samples - overlap_samples
    n_strides = max(1, (len(samples) - overlap_samples) // stride_samples)

    # Time stride for converting frame offsets to seconds
    with _model_lock:
        model_wrapper.get_model()
        time_stride = model_wrapper.model.cfg.preprocessor.window_stride * 4

    # Lightweight normalization for dedup matching: digits <-> words
    _num_map = {
        "0": "zero", "1": "one", "2": "two", "3": "three", "4": "four",
        "5": "five", "6": "six", "7": "seven", "8": "eight", "9": "nine",
        "10": "ten",
    }
    _rev_num_map = {v: k for k, v in _num_map.items()}

    def _norm(s):
        s = s.lower().strip().strip(",.").strip()
        return _num_map.get(s, _rev_num_map.get(s, s))

    # Each entry: (midpoint_abs, text, is_center)
    all_words: list[tuple[float, str, bool]] = []
    num_chunks = 0

    with _model_lock:
        _apply_decoding_config(timestamps=True)
        try:
            for chunk_idx in range(0, n_strides):
                start = chunk_idx * stride_samples
                end = min(start + chunk_samples, len(samples))
                if end - start < sample_rate * 1.0:
                    break
                num_chunks += 1

                chunk = samples[start:end]
                chunk_abs_start = start / sample_rate
                chunk_abs_end = end / sample_rate

                with tempfile.NamedTemporaryFile(delete=False, suffix=".wav") as tmp:
                    scipy.io.wavfile.write(tmp.name, sample_rate, (chunk * 32768.0).astype(np.int16))
                    tmp_path = tmp.name

                with torch.inference_mode(), \
                     torch.autocast(device_type="cuda", dtype=torch.bfloat16):
                    output = model_wrapper.get_model().transcribe(
                        [tmp_path], timestamps=True
                    )[0]

                os.remove(tmp_path)

                # Boundaries for this chunk's trusted center region
                center_left = chunk_abs_start + (overlap_sec / 2 if chunk_idx > 0 else 0)
                center_right = chunk_abs_end - (overlap_sec / 2 if end < len(samples) else 0)

                raw_words = (output.timestamp or {}).get("word", [])
                for w in raw_words:
                    if isinstance(w, dict):
                        w_text = w.get("word", w.get("char", ""))
                        w_start = w.get("start", w.get("start_time", None))
                        w_end = w.get("end", w.get("end_time", None))
                        if w_start is None:
                            w_start = (w.get("start_offset", 0) or 0) * time_stride
                        if w_end is None:
                            w_end = (w.get("end_offset", 0) or 0) * time_stride
                        w_start = float(w_start) + chunk_abs_start
                        w_end = float(w_end) + chunk_abs_start
                        mid = (w_start + w_end) / 2
                        is_center = center_left <= mid < center_right
                        all_words.append((mid, w_text, is_center, w_start, w_end))
        finally:
            _apply_decoding_config(timestamps=model_wrapper.timestamps_enabled)

    os.remove(wav_path)

    if not all_words:
        model_wrapper.done()
        return {"text": "", "chunks": num_chunks, "buffered": True}

    # Sort by midpoint
    all_words.sort(key=lambda x: x[0])

    # Phase 1: add all center-region words unconditionally
    kept: list[tuple[str, float, float, float]] = []
    # (raw_text, midpoint, start, end)
    for mid, text, is_center, ws, we in all_words:
        if is_center:
            kept.append((text, mid, ws, we))

    # Phase 2: add overlap-edge words only if they don't duplicate
    # a nearby center word (using normalized comparison)
    def _is_dup_candidate(candidate_text, candidate_mid, existing, window=0.3):
        """Check if candidate matches any existing word within time window."""
        cn = _norm(candidate_text)
        for ex_text, ex_mid, _, _ in existing:
            if abs(candidate_mid - ex_mid) < window and _norm(ex_text) == cn:
                return True
        return False

    for mid, text, is_center, ws, we in all_words:
        if not is_center and not _is_dup_candidate(text, mid, kept):
            kept.append((text, mid, ws, we))

    # Phase 3: final pass — remove remaining near-duplicates among kept words
    kept.sort(key=lambda x: x[1])
    final_text: list[str] = []
    final_ts: list[dict] = []
    last_mid = -100.0
    last_norm = None
    for text, mid, ws, we in kept:
        n = _norm(text)
        if mid - last_mid < 0.08 and n == last_norm:
            continue
        final_text.append(text)
        if timestamps:
            final_ts.append({"word": text, "start": ws, "end": we})
        last_mid = mid
        last_norm = n

    text = " ".join(final_text)
    response: dict[str, object] = {"text": text, "chunks": num_chunks, "buffered": True}
    model_wrapper.done()
    if timestamps and final_ts:
        response["timestamps"] = {"word": final_ts}
    return response


# -------------------------------
# Progressive generator-style transcription (Level 2)
#   Preprocess audio once → slide windows → encoder per window →
#   stable center extraction → persistent TDT decoder state.
# -------------------------------
# This endoint encodes the entire audio file in 1 pass (memory scales with the length of the file). 
# it then decodes progressively in chunks... 
# useful for testing transcription quality against other endpoints. recommended primarily for experimentation. 
@app.post("/transcribe_progressive")
async def transcribe_progressive(
    audio: UploadFile = File(...),
    window_sec: float = Form(6.0),
    full: bool = Form(False),
):
    """Tier 1 — Pre-encode once, slice, stateful decoder, SSE.

    Encodes the full audio in one pass (memory scales with duration), then
    slices the encoder output into windows and decodes each window with a
    persistent TDT decoder state.  SSE events carry the incremental text.

    Best for files up to ~1-2 hours on an 8 GB GPU (~4-5 GB VRAM peak).

    Parameters
    ----------
    audio : UploadFile
        Audio file (WAV recommended; ffmpeg converts other formats).
    window_sec : float, default 6.0
        Duration of each decoder window in seconds.  Smaller = more frequent
        SSE updates with no extra compute cost (encode is already done).
    full : bool, default False
        If True, SSE events include the full cumulative text in a "text"
        field.  If False (default), only "delta" (new text since last event)
        is sent to save bandwidth.
    """
    import scipy.io.wavfile

    model = model_wrapper.model

    # Save & convert uploaded audio to 16kHz mono WAV
    with tempfile.NamedTemporaryFile(delete=False, suffix=Path(audio.filename).suffix) as src:
        src.write(await audio.read())
        src_path = src.name
    with tempfile.NamedTemporaryFile(delete=False, suffix=".wav") as wav:
        wav_path = wav.name
    subprocess.run(
        ["ffmpeg", "-y", "-i", src_path, "-ac", "1", "-ar", "16000", "-vn", "-c:a", "pcm_s16le", wav_path],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True,
    )
    os.remove(src_path)

    # Load raw audio samples
    sr, samples = scipy.io.wavfile.read(wav_path)
    os.remove(wav_path)
    samples = samples.astype(np.float32) / 32768.0

    audio_tensor = torch.from_numpy(samples).unsqueeze(0).to(model.device)
    audio_len = torch.tensor([samples.shape[0]], device=model.device)

    # ------------------------------------------------------------
    # Step 0: Disable timestamps in decoding (TDT dict format
    # conflicts with Hypothesis.merge_())
    # ------------------------------------------------------------
    orig_decoding_cfg = OmegaConf.create(model.cfg.decoding)
    decoding_cfg = OmegaConf.create(orig_decoding_cfg)
    decoding_cfg.compute_timestamps = False
    decoding_cfg.word_timestamps = False
    model.change_decoding_strategy(decoding_cfg=decoding_cfg)

    # ------------------------------------------------------------
    # Step 1: Process full audio through encoder (preprocessor + encoder)
    # ------------------------------------------------------------
    model.eval()
    def _encode():
        with _model_lock:
            with torch.inference_mode():
                return model.forward(
                    input_signal=audio_tensor, input_signal_length=audio_len,
                )
    encoded, encoded_len = await asyncio.to_thread(_encode)
    total_sec = samples.shape[0] / sr
    T_enc = encoded.shape[-1]
    enc_stride = total_sec / T_enc

    win_enc = max(1, int(window_sec / enc_stride))

    prev_hyp = None
    total_text = ""
    num_windows = 0

    if win_enc >= T_enc:
        windows = [(0, T_enc)]
    else:
        windows = [(s, min(s + win_enc, T_enc)) for s in range(0, T_enc, win_enc)]
        if windows and windows[-1][1] - windows[-1][0] < 1:
            windows.pop()
    total_windows = len(windows)
    last_text = ""

    def generate():
        nonlocal prev_hyp, total_text, last_text, num_windows

        for start, end in windows:
            num_windows += 1
            enc_slice = encoded[:, :, start:end]
            enc_len = torch.tensor([end - start], device=model.device)

            with _model_lock:
                with torch.inference_mode():
                    hyps = model.decoding.rnnt_decoder_predictions_tensor(
                        encoder_output=enc_slice,
                        encoded_lengths=enc_len,
                        return_hypotheses=True,
                        partial_hypotheses=[prev_hyp] if prev_hyp is not None else None,
                    )
            prev_hyp = hyps[0]
            total_text = prev_hyp.text
            delta = total_text[len(last_text):]
            last_text = total_text
            is_last = num_windows == total_windows

            payload = {"delta": delta, "window": num_windows, "total": total_windows, "done": is_last}
            if full:
                payload["text"] = total_text
            yield f"data: {json.dumps(payload)}\n\n"

    return StreamingResponse(generate(), media_type="text/event-stream")


# -------------------------------
# Tier 2 — Chunked file upload (constant memory, any file size)
#   Reads WAV in chunks, encodes each independently, stateful decoder,
#   SSE delta stream. overlap_sec controls edge context for the encoder.
#   Set to 0 to test no-overlap behavior.
# -------------------------------
# This is the same behavior as transcribed_buffered. The only differrence is that this yields back 
# the chunks of the transcript as they become available. 
@app.post("/transcribe_chunked")
async def transcribe_chunked(
    audio: UploadFile = File(...),
    window_sec: float = Form(6.0),
    overlap_sec: float = Form(3.0),
    margin_pct: float = Form(0.0),
    full: bool = Form(False),
):
    """Tier 2 — Chunked encode, stateful decoder, SSE.  Constant memory.

    Reads the audio file in fixed-size chunks, encodes each chunk
    independently (constant VRAM regardless of file length), trims the
    edge encoder frames that have incomplete acoustic context, and feeds
    the stable center to a persistent TDT decoder.  SSE events carry the
    incremental text.

    Handles arbitrarily long files (20+ hours).

    Parameters
    ----------
    audio : UploadFile
        Audio file (WAV recommended; ffmpeg converts other formats).
    window_sec : float, default 6.0
        Duration of each decoder's stable center in seconds.  Larger
        values reduce encode overhead but increase latency between SSE
        events.
    overlap_sec : float, default 3.0
        Extra audio read on each side of the window for encoder context
        (~1.5s per side).  The edge encoder frames are discarded before
        decoding.  Below ~3s total, boundary artifacts (duplicate words)
        appear.  Pure silence or noise padding does not substitute for
        real audio overlap.
    margin_pct : float, default 0.0
        Additional encoder frames to discard from each side, as a
        percentage of (window + overlap).  Useful if boundary artifacts
        persist with the default overlap.
    full : bool, default False
        If True, SSE events include the full cumulative text.
    """
    import wave
    import scipy.io.wavfile

    model = model_wrapper.model

    with tempfile.NamedTemporaryFile(delete=False, suffix=Path(audio.filename).suffix) as src:
        src.write(await audio.read())
        src_path = src.name
    with tempfile.NamedTemporaryFile(delete=False, suffix=".wav") as wav:
        wav_path = wav.name
    subprocess.run(
        ["ffmpeg", "-y", "-i", src_path, "-ac", "1", "-ar", "16000", "-vn", "-c:a", "pcm_s16le", wav_path],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True,
    )
    os.remove(src_path)

    # Disable timestamps in decoding
    orig_decoding_cfg = OmegaConf.create(model.cfg.decoding)
    decoding_cfg = OmegaConf.create(orig_decoding_cfg)
    decoding_cfg.compute_timestamps = False
    decoding_cfg.word_timestamps = False
    model.change_decoding_strategy(decoding_cfg=decoding_cfg)

    with wave.open(wav_path, 'rb') as wf:
        sr = wf.getframerate()
        total_frames = wf.getnframes()

    win_samp = int(window_sec * sr)
    ovlp_samp = int(overlap_sec * sr)
    stride_samp = win_samp

    model.eval()

    prev_hyp = None
    total_text = ""
    last_text = ""
    num_windows = 0
    total_windows = max(1, (total_frames + stride_samp - 1) // stride_samp)

    def generate():
        nonlocal prev_hyp, total_text, last_text, num_windows
        _wf = wave.open(wav_path, 'rb')
        for chunk_start in range(0, total_frames, stride_samp):
            num_windows += 1

            read_start = max(0, chunk_start - ovlp_samp // 2)
            read_end = min(total_frames, chunk_start + win_samp + ovlp_samp // 2)

            _wf.setpos(read_start)
            frames = _wf.readframes(read_end - read_start)
            samples = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0

            audio_tensor = torch.from_numpy(samples).unsqueeze(0).to(model.device)
            audio_len = torch.tensor([samples.shape[0]], device=model.device)

            with _model_lock:
                with torch.inference_mode():
                    encoded, encoded_len = model.forward(
                        input_signal=audio_tensor, input_signal_length=audio_len,
                    )

            # Discard edge encoder frames
            enc_stride = (read_end - read_start) / sr / encoded.shape[-1]
            base_discard_before = (chunk_start - read_start) / sr / enc_stride if chunk_start > 0 else 0
            base_discard_after = (read_end - (chunk_start + win_samp)) / sr / enc_stride if (chunk_start + win_samp) < total_frames else 0
            extra = int(window_sec * margin_pct / 100 / enc_stride) if enc_stride > 0 else 0
            discard_before = int(base_discard_before) + extra
            discard_after = int(base_discard_after) + extra

            T_enc = encoded.shape[-1]
            if discard_before + discard_after < T_enc:
                encoded = encoded[:, :, discard_before:T_enc - discard_after]

            enc_len = torch.tensor([encoded.shape[-1]], device=model.device)
            with _model_lock:
                with torch.inference_mode():
                    hyps = model.decoding.rnnt_decoder_predictions_tensor(
                        encoder_output=encoded,
                        encoded_lengths=enc_len,
                        return_hypotheses=True,
                        partial_hypotheses=[prev_hyp] if prev_hyp is not None else None,
                    )
            prev_hyp = hyps[0]
            total_text = prev_hyp.text
            delta = total_text[len(last_text):]
            last_text = total_text
            is_last = num_windows >= total_windows
            payload = {"delta": delta, "window": num_windows, "total": total_windows, "done": is_last}
            if full:
                payload["text"] = total_text
            yield f"data: {json.dumps(payload)}\n\n"

        _wf.close()
        os.remove(wav_path)

    return StreamingResponse(generate(), media_type="text/event-stream")


# -------------------------------
# Tier 3 — Live streaming (WebSocket)
# -------------------------------
# Same logic as transcribe_chunked... but now you ahve a long lived connected and you no longer send in 
# a single file... you send in live audio chunks that are accumulated and processed. 
_model_lock = threading.Lock()
@app.websocket("/transcribe_live")
async def transcribe_live(websocket: WebSocket):
    """Live streaming transcription via WebSocket.

    Client sends raw PCM audio chunks (int16, 16000 Hz, mono) as binary
    frames.  Server buffers, encodes windows with overlap, and sends back
    JSON messages with incremental transcription.

    Parameters the client can send as the first text message:
      window_sec : float (default 1.0)  — core region per decode step
      overlap_sec : float (default 3.0) — total acoustic context (split evenly L/R)
    """
    await websocket.accept()

    model = model_wrapper.model
    sr = 16000

    audio_buffer = np.array([], dtype=np.int16)

    # Read optional config from first message (text or binary JSON)
    window_sec = 1.0
    overlap_sec = 3.0
    try:
        first = await asyncio.wait_for(websocket.receive(), timeout=1.0)
        if first.get("type") == "websocket.receive":
            if "text" in first:
                cfg = json.loads(first["text"])
                window_sec = float(cfg.get("window_sec", window_sec))
                overlap_sec = float(cfg.get("overlap_sec", overlap_sec))
            elif "bytes" in first and len(first["bytes"]) > 0:
                chunk = np.frombuffer(first["bytes"], dtype=np.int16)
                audio_buffer = np.concatenate([audio_buffer, chunk])
    except (asyncio.TimeoutError, WebSocketDisconnect, Exception):
        pass

    model.eval()

    processed_pos = 0  # samples consumed so far from buffer
    prev_hyp = None
    total_text = ""
    # Fixed encoder frame grid: 80ms per encoder frame (1280 samples)
    ENC_HOP = 1280  # 80ms at 16kHz, verify with model.encoder.subsampling_factor
    base_win_samp = max(ENC_HOP, round(window_sec * sr / ENC_HOP) * ENC_HOP)
    win_samp = base_win_samp
    ovlp_half = max(ENC_HOP, round(overlap_sec / 2 * sr / ENC_HOP) * ENC_HOP)

    # ── Two-task architecture ──────────────────────────────────────────
    # Receiver: continuously reads WebSocket, pushes bytes to a queue.
    # Processor: reads from queue, runs GPU inference, sends results.
    audio_queue: asyncio.Queue[bytes | None] = asyncio.Queue()
    _rx = [len(audio_buffer)]  # shared counter: samples received so far

    async def _receiver():
        try:
            while True:
                raw = await websocket.receive()
                if raw.get("type") == "websocket.disconnect":
                    await audio_queue.put(None)
                    return
                if raw.get("type") == "websocket.receive":
                    if "text" in raw:
                        try:
                            ctl = json.loads(raw["text"])
                            if ctl.get("eos"):
                                await audio_queue.put(None)
                                return
                        except json.JSONDecodeError:
                            pass
                        continue
                    data = raw.get("bytes", b"")
                    if len(data) == 0:
                        await audio_queue.put(None)
                        return
                    _rx[0] += len(data) // 2  # int16 → samples
                    await audio_queue.put(data)
        except WebSocketDisconnect:
            await audio_queue.put(None)

    async def _processor():
        nonlocal processed_pos, prev_hyp, total_text, win_samp
        buf = audio_buffer.copy() if len(audio_buffer) > 0 else np.array([], dtype=np.int16)
        pp = processed_pos
        ph = prev_hyp
        tt = total_text
        ws = win_samp
        finalized = pp       # total samples decoded
        _eos_drained = False

        while True:
            item = await audio_queue.get()
            if item is None:  # EOS sentinel
                break
            # Drain all queued items into buffer at once
            items = [item]
            _eos_drained = False
            while not audio_queue.empty():
                try:
                    nxt = audio_queue.get_nowait()
                    if nxt is None:
                        _eos_drained = True
                        break
                    items.append(nxt)
                except asyncio.QueueEmpty:
                    break
            for it in items:
                buf = np.concatenate([buf, np.frombuffer(it, dtype=np.int16)])

            backlog = _rx[0] - finalized
            target_total = ws + ovlp_half

            # Adaptive grow based on true backlog
            while backlog > target_total and ws < 10 * sr:
                target_win = min(backlog * 0.5, 10 * sr)
                target_win = max(target_win, ws + ENC_HOP)
                target_win = int(target_win / ENC_HOP) * ENC_HOP
                ws = min(int(target_win), int(10 * sr))
                target_total = ws + ovlp_half


            if pp == 0 and len(buf) < ws:
                try:
                    await websocket.send_json({"buffering": True, "received_sec": round(len(buf) / sr, 2)})
                except Exception:
                    pass

            # Process windows
            first = True
            while pp + ws + ovlp_half <= len(buf):
                def _run(start):
                    nonlocal ph, tt
                    read_start = max(0, start - ovlp_half)
                    read_end = min(len(buf), start + ws + ovlp_half)
                    seg = buf[read_start:read_end]
                    sf = seg.astype(np.float32) / 32768.0
                    t = torch.from_numpy(sf).unsqueeze(0).to(model.device)
                    ln = torch.tensor([sf.shape[0]], device=model.device)
                    with torch.inference_mode():
                        enc, enc_len = model.forward(input_signal=t, input_signal_length=ln)
                        valid = int(enc_len[0].item())
                        cs = (start - read_start) // ENC_HOP
                        ce = (start + ws - read_start) // ENC_HOP
                        if ce <= cs or ce > valid:
                            raise RuntimeError(f"bad core {cs}:{ce}, valid={valid}, tensor={enc.shape[-1]}")
                        enc = enc[:, :, cs:ce]
                        hyps = model.decoding.rnnt_decoder_predictions_tensor(
                            encoder_output=enc,
                            encoded_lengths=torch.tensor([enc.shape[-1]], device=model.device),
                            return_hypotheses=True,
                            partial_hypotheses=[ph] if ph is not None else None,
                        )
                    ph = hyps[0]
                    new_text = ph.text[len(tt):]
                    tt = ph.text
                    return new_text

                await asyncio.to_thread(_model_lock.acquire)
                try:
                    delta = await asyncio.to_thread(_run, pp)
                finally:
                    _model_lock.release()
                pp += ws
                if delta:
                    try:
                        await websocket.send_json({"delta": delta, "text": tt, "done": False})
                    except Exception:
                        pass
                finalized += ws

            # Shrink window back toward base if backlog is clear
            backlog = _rx[0] - finalized
            if ws > base_win_samp and backlog < ws * 0.5:
                ws = max(base_win_samp, ws - 5 * ENC_HOP)
                target_total = ws + ovlp_half

            # Trim buffer — keep only what left context needs
            keep_from = max(0, pp - ovlp_half)
            if keep_from > 0:
                buf = buf[keep_from:].copy()
                pp -= keep_from

            if _eos_drained:
                break

        # EOS: flush remaining
        while pp < len(buf):
            fw = len(buf) - pp  # take everything remaining
            read_start = max(0, pp - ovlp_half)
            read_end = min(len(buf), pp + fw + ovlp_half)
            seg = buf[read_start:read_end]
            sf = seg.astype(np.float32) / 32768.0
            t = torch.from_numpy(sf).unsqueeze(0).to(model.device)
            ln = torch.tensor([sf.shape[0]], device=model.device)

            def _flush_run():
                nonlocal ph, tt
                with torch.inference_mode():
                    enc, enc_len = model.forward(input_signal=t, input_signal_length=ln)
                    valid = int(enc_len[0].item())
                    cs = (pp - read_start) // ENC_HOP
                    import math
                    ce = min(math.ceil((pp + fw - read_start) / ENC_HOP), valid)
                    if ce <= cs:
                        raise RuntimeError(f"EOS bad core {cs}:{ce}, valid={valid}, tensor={enc.shape[-1]}")
                    enc = enc[:, :, cs:ce]
                    hyps = model.decoding.rnnt_decoder_predictions_tensor(
                        encoder_output=enc,
                        encoded_lengths=torch.tensor([enc.shape[-1]], device=model.device),
                        return_hypotheses=True,
                        partial_hypotheses=[ph] if ph is not None else None,
                    )
                ph = hyps[0]
                new_text = ph.text[len(tt):]
                tt = ph.text
                return new_text

            await asyncio.to_thread(_model_lock.acquire)
            try:
                delta = await asyncio.to_thread(_flush_run)
            finally:
                _model_lock.release()
            pp += fw
            if delta:
                try:
                    await websocket.send_json({"delta": delta, "text": tt, "done": False})
                except Exception:
                    pass

        try:
            await websocket.send_json({"delta": "", "text": tt, "done": True})
        except Exception:
            pass

    try:
        await asyncio.gather(
            asyncio.create_task(_receiver()),
            asyncio.create_task(_processor()),
        )
    except WebSocketDisconnect:
        pass
