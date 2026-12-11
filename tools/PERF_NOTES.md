# Performance Notes

## What are the speedups?

The C speedups (`_speedups.c` / `_speedups_fast.c`) handle audio resampling and WAV encoding — the only two math-heavy operations in the hot path. They exist so we don't need numpy as a dependency. NumPy would add ~10 MB to the install; these speedups cost about 15 KB.

## How it works

### `resample()` — sample rate conversion

Converts audio from the mic's native sample rate (e.g. 48 kHz) down to 16 kHz for the STT API. Uses linear interpolation. The loop is "peeled" — the last output sample is handled separately, making the main loop branchless for better auto-vectorization.

Skipped entirely if the mic is already 16 kHz (common for speech-oriented mics).

### `encode_wav()` — float → int16 conversion

Scales `float` samples from range [-1.0, 1.0] to int16 range [-32768, 32767], then writes as 16-bit signed integers. Results are written directly into a pre-allocated Python `array('h')` via CFFI, zero-copy from C into Python memory.

## C speedups

Two C source files in `stt_flow/`, both exposing the same `resample()` and `encode_wav()` functions:

| File | `encode_wav` | Output range | Speed |
|------|-------------|--------------|-------|
| `_speedups.c` | `src[i] * 32767.0f` + clip to [-32768, 32767] | Full int16 range | clipping |
| `_speedups_fast.c` | `src[i] * 32766.0f` (no clip) | Max value = 32766 | branchless |

The branchless version (`_speedups_fast.c`) is ~2.7× faster because removing the `if/else` clip lets GCC auto-vectorize the loop trivially.

**Trade-off**: `_speedups_fast.c` sacrifices 1 Least Significant Bit (LSB) of dynamic range (max amplitude 32766 instead of 32767, a 0.003% difference). Imperceptible. Both produce valid WAV files.

**Recommendation**: Use `_speedups_fast.c` for speed. Keep `_speedups.c` as a correctness reference. Delete whichever you don't need.

## Benchmarks (48 kHz mono, 3s utterance)

| Implementation | Time     | vs pure Python |
|----------------|----------|----------------|
| Pure Python    | ~19 ms   | 1×             |
| C (prealloc)   | ~0.1 ms  | ~190×          |
| numpy          | ~1.5 ms  | ~13×           |

## C vs numpy — extreme durations (120s, 16 kHz)

| Implementation | Time | vs numpy |
|----------------|------|----------|
| C (alloc per call) | 5.5 ms | 0.56× |
| C (prealloc, CFFI buffer) | 4.1 ms | 0.76× |
| **C (prealloc, Python array)** | **0.5 ms** | **6.2×** |
| numpy | 3.1 ms | 1× |

The Python array approach eliminates the CFFI bridge copy (`bytes(ffi.buffer(...))`) and writes C output directly into Python memory via `ffi.from_buffer()`. The WAV writer reads directly from the array via `memoryview` — no intermediate copies.

## Benchmarks (40s, 48 kHz — resample + encode)

| Implementation | Time | vs numpy |
|----------------|------|----------|
| C (prealloc, Python array) | **1.6 ms** | **7.9×** |
| numpy | 12.7 ms | 1× |

## Buffer management

- Pre-allocated at startup based on `buffer_duration` config (default 30s)
- Grows on demand for longer recordings
- Idle timer (`buffer_idle_reset`, default 300s) resets buffers back to default size after inactivity
- `_enc_arr` is a Python `array('h')` — C writes into it via `ffi.from_buffer("short[]", arr)`
- `_rs_buf` is a CFFI `float[]` — keeps resample output, grows if needed

## Resample optimization: peeled loop

The last output sample maps exactly to the last source sample with `frac = 0`. Handling it outside the main loop removes the boundary check from every iteration:

```c
for (int t = 0; t < last_tgt; t++) {
    // no boundary check needed — idx+1 is always valid
    out[t] = ...;
}
out[last_tgt] = src[last_src];  // last sample, frac=0
```

## Validation

C resample matches pure Python perfectly (byte-for-byte).
C encode (both variants) matches numpy perfectly (byte-for-byte).
Pure Python encode differs from both by 1 LSB at rounding boundaries — imperceptible.

## Build profiles

- `safe`: portable `-O2`, runs on any CPU
- `native`: `-O3 -march=native -ffast-math -flto`, optimized for the build machine only
- `custom`: user-specified compiler flags

Usage:
```bash
# Standard encode (clipped)
python tools/build_speedups.py safe --source stt_flow/_speedups.c

# Fast encode (branchless)
python tools/build_speedups.py safe --source stt_flow/_speedups_fast.c

# Max speed for your machine
python tools/build_speedups.py native --source stt_flow/_speedups_fast.c
```
