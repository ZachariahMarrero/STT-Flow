# Parakeet CUDA server

GPU-accelerated transcription server for the NeMo Parakeet TDT model.
Supports both CUDA and CPU inference with a managed model lifecycle
(automatic GPU→CPU→disk offloading based on idle time). Runtime VRAM
requirement is ~6 GB at FP32, ~3 GB at BF16, plus CUDA overhead.

BF16 reduces VRAM by ~50%. To create a BF16 checkpoint, follow the
instructions in `HOWTO_MAKE_A_BF16_CHECKPOINT.md`.

**Experimental:** This server exposes more model internals than typical
STT servers — word-level timestamps, token confidence scores, beam
search, streaming, and chunked/long-audio processing. In the initial
STT-Flow client release, only the `/transcribe` endpoint is used; the
additional features are available for future use or manual testing.

## Endpoints

### Basics

### `POST /transcribe`
Single-pass offline transcription. Best quality, highest peak VRAM.
Good for files up to ~1 hour on an 8 GB GPU.

**Parameters:**
- `audio` (file) — WAV audio
- `timestamps` (bool, default false) — return word-level timing
- `preserve_alignments`, `preserve_token_confidence`, `preserve_word_confidence`
  (bool, default unset) — override global config per-request

**Returns:** `{"text": "...", "timestamps": {...}}`

**When to use:** Default endpoint for dictation. Simple, fast, accurate.

---

### `POST /transcribe_beam`
Same as `/transcribe` but with beam search decoding. Returns multiple
hypotheses with confidence scores.

**Parameters:**
- `file` (file) — WAV audio
- `beam_size` (int, default 4) — number of hypotheses

**Returns:** `{"text": "...", "score": ..., "token_confidence": [...], "timestamps": {...}}`

**When to use:** When you want ranked alternative transcriptions.

---

## Streaming / long audio

### `POST /transcribe_buffered`
Processes audio in independent chunks with overlap. Constant memory
regardless of audio length. Decoder state carries over between chunks.

**Parameters:**
- `audio` (file) — any format (converted via ffmpeg)
- `chunk_sec` (float, default 30.0) — audio per chunk
- `overlap_sec` (float, default 5.0) — acoustic context on each side

Net new audio per chunk = `chunk_sec - 2 × overlap_sec`. Overlap
should be at least ~1.5s per side for clean boundary stitching.

**Returns:** `{"text": "...", "chunks": N, "buffered": true}`

**When to use:** Long audio (> 30 min), or when VRAM is constrained.
Prefer over the streaming mode for quality.

---

### `POST /transcribe_progressive`
Encodes full audio once (memory scales with duration), then slices
encoder output into windows and decodes each one with persistent
decoder state. Streams partial results via SSE.

**Parameters:**
- `audio` (file) — WAV audio
- `window_sec` (float, default 6.0) — decoder window
- `full` (bool, default false) — return full text at end

**Returns:** SSE stream of incremental text, plus final if `full=true`.

**When to use:** When you want partial results during transcription
of a long file, but can fit the full audio in VRAM.

---

### `POST /transcribe_live` (WebSocket)
Live streaming from microphone. Client sends raw PCM chunks
(int16, 16000 Hz, mono) as binary frames. Server buffers, encodes
windows with overlap, sends JSON messages with incremental results.

**Config (send as first text message):**
- `window_sec` (float, default 1.0) — core region per decode step
- `overlap_sec` (float, default 3.0) — total acoustic context

Uses the same overlapping-window approach as buffered, not the native
streaming mode. No attention-mode switch needed, so quality matches
offline inference.

**When to use:** Real-time mic input. Preferred over the streaming
mode endpoint.

---

### `POST /transcribe_streaming`
NeMo's native cache-aware streaming pipeline. Requires switching to
`rel_pos` attention via `/set_streaming_mode` first.

**Quality warning:** This model was trained with `rel_pos_local_attn`
and switching to `rel_pos` causes encoder output drift and degraded
WER. Prefer `/transcribe_live` (WebSocket) or `/transcribe_buffered`
for streaming use cases.

---

## Configuration

### `POST /set_attention_window`
Changes the encoder's local attention context.

**Parameters:** `left_window`, `right_window` (int, default [128,128])
— frames of context on each side (~80ms per frame).

### `POST /set_timestamps_enabled`
Toggle timestamp computation globally.

**Parameters:** `enabled` (bool)

### `POST /set_offload_config`
Adjust GPU→CPU→disk offload timers at runtime.

**Parameters:** `offload_gpu_idle`, `offload_cpu_idle` (seconds),
`offload_skip_cpu` (bool)

### `POST /set_streaming_mode` / `POST /set_offline_mode`
Switch between `rel_pos` (streaming) and `rel_pos_local_attn`
(offline) attention. Only needed if using `/transcribe_streaming`.
