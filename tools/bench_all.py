import math
import platform
import sys
import time
from array import array
from pathlib import Path

TARGET_RATE = 16000
HERE = Path(__file__).parent


# ── signal generator ───────────────────────────────────────────────────

def gen_sine(rate: int, dur: float, channels: int = 1) -> array:
    n = int(rate * dur)
    data = array("f", [0.0]) * (n * channels)
    for i in range(n):
        val = math.sin(2.0 * math.pi * 440.0 * i / rate)
        for c in range(channels):
            data[i * channels + c] = val
    return data


# ── pure Python (current recorder.py) ──────────────────────────────────

def pp_resample(audio: array, rate: int, channels: int) -> array:
    if rate == TARGET_RATE:
        return audio
    n_frames = len(audio) // channels
    target = int(n_frames * TARGET_RATE / rate)
    if target < 1:
        return array("f", [0.0]) * channels
    scale = (n_frames - 1) / (target - 1)
    out = array("f", [0.0]) * (target * channels)
    for c in range(channels):
        src = audio[c::channels]
        for t in range(target):
            pos = t * scale
            idx = int(pos)
            frac = pos - idx
            if idx + 1 < n_frames:
                val = src[idx] + (src[idx + 1] - src[idx]) * frac
            else:
                val = src[idx]
            out[t * channels + c] = val
    return out


def pp_encode(audio: array, channels: int) -> bytes:
    import io, wave
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(TARGET_RATE)
        raw = array("h", (
            int(s * 32767.0) if -1.0 <= s <= 1.0
            else (-32768 if s < -1.0 else 32767)
            for s in audio
        ))
        wf.writeframes(raw.tobytes())
    return buf.getvalue()


# ── numpy ──────────────────────────────────────────────────────────────

HAS_NP = False
np_resample = None
np_encode = None

try:
    import numpy as np
    HAS_NP = True

    def np_resample_impl(audio, rate, channels):
        if rate == TARGET_RATE:
            return audio
        n = len(audio)
        target = int(n * TARGET_RATE / rate)
        x_old = np.arange(n)
        x_new = np.linspace(0, n - 1, target)
        if audio.ndim == 1:
            return np.interp(x_new, x_old, audio).astype(np.float32)
        out = np.zeros((target, audio.shape[1]), dtype=np.float32)
        for c in range(audio.shape[1]):
            out[:, c] = np.interp(x_new, x_old, audio[:, c])
        return out

    def np_encode_impl(audio, channels):
        import io, wave
        int16 = np.clip(audio * 32767, -32768, 32767).astype(np.int16)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(channels)
            wf.setsampwidth(2)
            wf.setframerate(TARGET_RATE)
            wf.writeframes(int16.tobytes())
        return buf.getvalue()

    np_resample = np_resample_impl
    np_encode = np_encode_impl
except ImportError:
    pass


# ── C speedups ─────────────────────────────────────────────────────────

HAS_C = False
c_resample = None
c_encode = None

system = platform.system().lower()
machine = platform.machine().lower()

profiles = ["native", "safe", "custom", ""]
extensions = {  # map system -> list of extensions to try
    "windows": [".dll"],
    "darwin":  [".dylib", ".so"],
}.get(system, [".so"])

candidates = []
for profile in profiles:
    for ext in extensions:
        tag = f"_{profile}_" if profile else "_"
        candidates.append(HERE / f"_speedups{tag}{system}_{machine}{ext}")

lib_path = None
for p in candidates:
    if p.exists():
        lib_path = p
        break

if lib_path:
    try:
        import cffi
        ffi = cffi.FFI()
        ffi.cdef("""
            void resample(float *out, const float *src, int n_frames, int target_frames, int channels);
            void encode_wav(short *out, const float *src, int n);
        """)
        lib = ffi.dlopen(str(lib_path))
        HAS_C = True

        def c_resample_impl(audio: array, rate: int, channels: int) -> array:
            if rate == TARGET_RATE:
                return audio
            n_frames = len(audio) // channels
            target = int(n_frames * TARGET_RATE / rate)
            if target < 1:
                return array("f", [0.0]) * channels
            buf_in = ffi.from_buffer("float[]", audio)
            buf_out = ffi.new("float[%d]" % (target * channels))
            lib.resample(buf_out, buf_in, n_frames, target, channels)
            result = array("f")
            result.frombytes(bytes(ffi.buffer(buf_out)))
            return result

        def c_encode_impl(audio: array, channels: int) -> bytes:
            import io, wave
            n = len(audio)
            buf_in = ffi.from_buffer("float[]", audio)
            buf_out = ffi.new("short[%d]" % n)
            lib.encode_wav(buf_out, buf_in, n)
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wf:
                wf.setnchannels(channels)
                wf.setsampwidth(2)
                wf.setframerate(TARGET_RATE)
                wf.writeframes(bytes(ffi.buffer(buf_out)))
            return buf.getvalue()

        c_resample = c_resample_impl
        c_encode = c_encode_impl

        # ── pre-allocated versions ──
        _c_state = [None, None]  # [rs_buf, enc_arr]

        def c_prealloc_resample(audio: array, rate: int, channels: int) -> array:
            if rate == TARGET_RATE:
                return audio
            n_frames = len(audio) // channels
            target = int(n_frames * TARGET_RATE / rate)
            if target < 1:
                return array("f", [0.0]) * channels
            need = target * channels
            if _c_state[0] is None or len(_c_state[0]) < need:
                _c_state[0] = ffi.new("float[%d]" % need)
            buf_in = ffi.from_buffer("float[]", audio)
            lib.resample(_c_state[0], buf_in, n_frames, target, channels)
            result = array("f")
            result.frombytes(bytes(ffi.buffer(_c_state[0], need * 4)))
            return result

        def c_prealloc_encode(audio: array, channels: int) -> bytes:
            import io, wave
            n = len(audio)
            if _c_state[1] is None or len(_c_state[1]) < n:
                _c_state[1] = array("h", [0]) * n
            buf_in = ffi.from_buffer("float[]", audio)
            buf_out = ffi.from_buffer("short[]", _c_state[1])
            lib.encode_wav(buf_out, buf_in, n)
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wf:
                wf.setnchannels(channels)
                wf.setsampwidth(2)
                wf.setframerate(TARGET_RATE)
                wf.writeframes(memoryview(_c_state[1])[:n])
            return buf.getvalue()

    except Exception as e:
        print(f"  [!!]   C lib found but load failed: {e}", file=sys.stderr)


# ── benchmark ──────────────────────────────────────────────────────────

def bench_one(label, rate, channels, dur, runs=500):
    data = gen_sine(rate, dur, channels)
    data_np = np.frombuffer(data, dtype=np.float32).reshape(-1, channels) if HAS_NP else None

    results = []

    # Pure Python
    t0 = time.perf_counter()
    for _ in range(runs):
        r = pp_resample(data, rate, channels)
        pp_encode(r, channels)
    results.append(("pp", (time.perf_counter() - t0) / runs * 1000))

    # C (alloc per call)
    if HAS_C:
        t0 = time.perf_counter()
        for _ in range(runs):
            r = c_resample(data, rate, channels)
            c_encode(r, channels)
        results.append(("c ", (time.perf_counter() - t0) / runs * 1000))

    # C (pre-allocated)
    if HAS_C:
        t0 = time.perf_counter()
        for _ in range(runs):
            r = c_prealloc_resample(data, rate, channels)
            c_prealloc_encode(r, channels)
        results.append(("c/p", (time.perf_counter() - t0) / runs * 1000))

    # NumPy
    if HAS_NP:
        t0 = time.perf_counter()
        for _ in range(runs):
            r = np_resample(data_np, rate, channels)
            np_encode(r, channels)
        results.append(("np", (time.perf_counter() - t0) / runs * 1000))

    line = f"  {label:>20s}:  " + "  ".join(f"{tag}={val:.1f}ms" for tag, val in results)
    if len(results) >= 2:
        base = results[0][1]
        others = "  ".join(f"{tag}/{results[0][0]}={base / val:.1f}x" for tag, val in results[1:])
        line += f"  ({others})"
    print(line)


cases = [
    ("16 kHz  mono", 16000, 1, 3.0),
    ("16 kHz  mono", 16000, 1, 10.0),
    ("48 kHz  mono", 48000, 1, 3.0),
    ("48 kHz  mono", 48000, 1, 10.0),
    ("48 kHz  stereo", 48000, 2, 3.0),
    ("48 kHz  stereo", 48000, 2, 10.0),
    ("96 kHz  mono", 96000, 1, 3.0),
    ("96 kHz  mono", 96000, 1, 10.0),
]

# longer_cases = [ 
#     ("40, 16", 16000,1, 40.0),
#     ("120, 16", 16000,1, 120.0),
#     ("40, 48", 48000, 1, 40.0)
# ]

avail = []
if HAS_C: avail += ["C(alloc)", "C(prealloc)"]
if HAS_NP: avail.append("numpy")
print(f"Benchmark: pure Python  +  {', '.join(avail) if avail else '(no speedups)'}\n")
for label, rate, channels, dur in cases:
    bench_one(label, rate, channels, dur)
