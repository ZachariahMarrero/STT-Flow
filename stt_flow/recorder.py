import io
import os
import platform
import subprocess
import sys
import threading
import wave
from array import array
from pathlib import Path

# Imported to ensure Nuitka bundles the probe module for compiled builds.
from . import _probe_speedup  # noqa: F401

sd = None  # type: ignore
try:
    import sounddevice as sd  # noqa: F811
except OSError as _sd_err:
    if "PortAudio" not in str(_sd_err) and "pa" not in str(_sd_err).lower():
        print(f"\n  Failed to load sounddevice: {_sd_err}", file=sys.stderr)
        sys.exit(1)

    # PortAudio not found — try a custom path from config before failing.
    _custom_path = None
    try:
        from . import config as _cfg_mod
        _custom_path = _cfg_mod.load().get("portaudio_lib_path", "")
    except Exception:
        pass

    if _custom_path:
        import ctypes.util
        from unittest.mock import patch

        _pa_path = Path(_custom_path).expanduser().resolve()
        if _pa_path.is_file():

            def _find_pa(name):
                if name == "portaudio":
                    return str(_pa_path)
                return ctypes.util.find_library(name)

            with patch("ctypes.util.find_library", _find_pa):
                try:
                    import sounddevice as sd  # noqa: F811
                except OSError:
                    pass  # fall through to error below

    if sd is None:
        print(
            "\n  PortAudio library not found — needed for microphone access.\n"
            "  Install with:\n"
            "    sudo apt install libportaudio2\n"
            "  (Fedora: sudo dnf install portaudio, macOS: brew install portaudio)\n"
            "\n  To use a manually extracted copy without sudo:\n"
            "    stt-flow --set portaudio_lib_path /path/to/libportaudio.so.2\n"
            "\n  Or the client can attempt to download and configure it for you:\n"
            "    stt-flow --install-portaudio\n"
            "\n  Then re-run the client.",
            file=sys.stderr,
        )
        sys.exit(1)


# Sentinel value representing the fake/test microphone.
# When device_index == FAKE_MIC_INDEX, AudioRecorder operates without a
# real sounddevice stream and produces silence on stop().
FAKE_MIC_INDEX = -1
FAKE_MIC_NAME = "Fake Mic (test-only)"


# ── C speedups ───────────────────────────────────────────────────────

_HERE = Path(__file__).parent

_ffi = None
_clib = None
C_PROFILE: str | None = None


def _load_c_lib():
    global _ffi, _clib, C_PROFILE

    system = platform.system().lower()
    machine = platform.machine().lower()
    for prefix in ["_speedups_fast", "_speedups"]:
        for profile in ["native", "safe", "custom", ""]:
            for ext in ([".dll"] if system == "windows" else [".so"] if system == "linux" else [".dylib", ".so"]):
                tag = f"_{profile}_" if profile else "_"
                p = _HERE / f"{prefix}{tag}{system}_{machine}{ext}"
                if p.exists():
                    import cffi
                    _ffi = cffi.FFI()
                    _ffi.cdef("""
                        void resample(float *out, const float *src, int n_frames, int target_frames, int channels);
                        void resample_seq(float *out, const float *src, int n_frames, int target_frames, int channels);
                        void encode_wav(short *out, const float *src, int n);
                        void encode_wav_noclip(short *out, const float *src, int n);
                    """)
                    try:
                        _clib = _ffi.dlopen(str(p))
                    except Exception:
                        import logging
                        logging.getLogger("stt-flow").warning(
                            "Failed to load %s speedup (%s) — trying next profile. "
                            "Recompile speedups with: ./scripts/compile.sh --c-speedups-only",
                            profile or "default", p.name,
                        )
                        _ffi = None
                        continue

                    # Verify CPU compatibility via subprocess
                    try:
                        is_compiled = "__compiled__" in globals()
                        if is_compiled:
                            cmd = [sys.argv[0], "--probe-speedup", profile]
                        else:
                            probe_path = _HERE / "_probe_speedup.py"
                            cmd = [sys.executable, str(probe_path), profile]
                        result = subprocess.run(cmd, capture_output=True, timeout=10)
                        ok = result.returncode == 0
                    except Exception:
                        ok = False

                    if not ok:
                        import logging
                        logging.getLogger("stt-flow").warning(
                            "%s speedup (%s) failed CPU probe — trying next profile. "
                            "Recompile speedups with: ./scripts/compile.sh --c-speedups-only",
                            profile or "default", p.name,
                        )
                        _clib = None
                        _ffi = None
                        continue

                    C_PROFILE = profile or "default"
                    return True
    return False


_has_c_cached: bool | None = None

def has_c() -> bool:
    """Lazily probe and cache whether C speedups are available."""
    global _has_c_cached
    if _has_c_cached is None:
        _has_c_cached = _load_c_lib()
    return _has_c_cached


class AudioRecorder:
    def __init__(
        self, rate: int = 16000, channels: int = 1,
        chunk_sec: float = 0.5, pre_roll_ms: int = 200,
        device_index: int | None = None,
        prealloc_sec: int = 30,
        idle_timeout_sec: int = 300,
        post_pad_sec: float = 0.25,
        wav_sample_width: int = 2,
    ):
        self.channels = channels
        self._target_rate = rate
        self._post_pad_sec = post_pad_sec
        self._wav_sample_width = wav_sample_width
        self.block_frames = int(rate * chunk_sec)
        self._pre_roll_ms = pre_roll_ms
        self._lock = threading.Lock()
        self._prealloc_sec = prealloc_sec
        self._idle_timeout_sec = idle_timeout_sec

        self._recording = False
        self._paused = False
        self._frames: list[array] = []

        self._ring_buf: list[array] = []
        self._ring_samples = 0

        if device_index == FAKE_MIC_INDEX:
            self._fake_device = True
            self._actual_rate = rate
            self._stream = None
            self._reset_timer = None
            return

        self._fake_device = False
        self._actual_rate = int(self._default_samplerate(device_index))

        # C speedup buffers
        self._rs_buf = None   # CFFI float buffer for resample output
        self._enc_arr = None  # Python array('h') for encode output
        self._reset_timer = None
        self._prealloc(max(prealloc_sec, 1))

        # Select optimal C functions at init time
        if _clib is not None:
            self._rs_fn = _clib.resample_seq if channels >= 2 else _clib.resample
            self._enc_fn = _clib.encode_wav_noclip if C_PROFILE == "native" else _clib.encode_wav
        else:
            self._rs_fn = None
            self._enc_fn = None

        kwargs = dict(
            samplerate=self._actual_rate,
            channels=channels,
            dtype="float32",
            blocksize=self.block_frames,
        )
        if device_index is not None:
            kwargs["device"] = device_index

        cb = self._callback_preroll if self._pre_roll_ms > 0 else self._callback_nopreroll
        self._stream = sd.RawInputStream(callback=cb, **kwargs)
        self._stream.start()

    def _prealloc(self, secs: int):
        if not has_c():
            return
        size = int(secs * self._target_rate) * self.channels
        self._rs_buf = _ffi.new("float[%d]" % size)
        self._enc_arr = array("h", [0]) * size

    # ── public API ──────────────────────────────────────────────────

    def _default_samplerate(self, device_index: int | None) -> int:
        if device_index is None or device_index == FAKE_MIC_INDEX:
            dev = sd.query_devices(kind="input")
        else:
            dev = sd.query_devices(device_index)
        return int(dev["default_samplerate"])

    def _callback_preroll(self, indata, frames, time_info, status):
        with self._lock:
            data = array("f")
            data.frombytes(bytes(indata))
            self._ring_buf.append(data)
            self._ring_samples += frames
            max_ring = int(self._actual_rate * self._pre_roll_ms / 1000)
            while self._ring_samples > max_ring and self._ring_buf:
                removed = self._ring_buf.pop(0)
                self._ring_samples -= len(removed) // self.channels
            if self._recording and not self._paused:
                self._frames.append(data)

    def _callback_nopreroll(self, indata, frames, time_info, status):
        with self._lock:
            if not self._recording or self._paused:
                return
            data = array("f")
            data.frombytes(bytes(indata))
            self._frames.append(data)

    @property
    def device_count(self):
        devices = sd.query_devices()
        result = []
        for i, info in enumerate(devices):
            if info["max_input_channels"] > 0:
                result.append((i, info["name"]))
        return result

    def start(self):
        if self._reset_timer:
            self._reset_timer.cancel()
            self._reset_timer = None
        with self._lock:
            self._frames = list(self._ring_buf)
            self._recording = True
            self._paused = False

    def toggle_pause(self) -> bool:
        """Pause or resume an in-progress recording. Returns the new paused state."""
        with self._lock:
            if not self._recording:
                return False
            self._paused = not self._paused
            return self._paused

    def stop(self) -> bytes:
        with self._lock:
            self._recording = False
            self._paused = False
            if not self._frames:
                if self._fake_device:
                    return self._encode_wav(array("f", [0.0]) * (self._target_rate * self.channels))
                return b""
            audio = array("f")
            for frame in self._frames:
                audio.extend(frame)

        pad = int(self._actual_rate * self._post_pad_sec)
        if pad > 0:
            audio.extend(array("f", [0.0]) * (pad * self.channels))

        if has_c() and self._wav_sample_width == 2:
            result = self._c_process(audio)
        else:
            result = self._encode_wav(self._resample(audio))

        if self._idle_timeout_sec > 0:
            self._reset_timer = threading.Timer(
                self._idle_timeout_sec, self._reset_buffers
            )
            self._reset_timer.daemon = True
            self._reset_timer.start()

        return result

    # ── C path ──────────────────────────────────────────────────────

    def _c_process(self, audio: array) -> bytes:
        rate = self._actual_rate
        channels = self.channels
        n_frames = len(audio) // channels
        target = int(n_frames * self._target_rate / rate)

        if rate != self._target_rate and target > 0:
            need = target * channels
            if len(self._rs_buf) < need:
                self._rs_buf = _ffi.new("float[%d]" % need)
            buf_in = _ffi.from_buffer("float[]", audio)
            self._rs_fn(self._rs_buf, buf_in, n_frames, target, channels)
            result = array("f")
            result.frombytes(bytes(_ffi.buffer(self._rs_buf, need * 4)))
        else:
            result = audio

        n = len(result)
        if self._enc_arr is None or len(self._enc_arr) < n:
            self._enc_arr = array("h", [0]) * n
        buf_in2 = _ffi.from_buffer("float[]", result)
        buf_out = _ffi.from_buffer("short[]", self._enc_arr)
        self._enc_fn(buf_out, buf_in2, n)

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(channels)
            wf.setsampwidth(self._wav_sample_width)
            wf.setframerate(self._target_rate)
            wf.writeframes(memoryview(self._enc_arr)[:n])
        return buf.getvalue()

    # ── pure Python fallback

    def _resample(self, audio: array) -> array:
        if self._actual_rate == self._target_rate:
            return audio

        n_frames = len(audio) // self.channels
        target_frames = int(n_frames * self._target_rate / self._actual_rate)

        if target_frames < 1:
            return array("f", [0.0]) * self.channels

        scale = (n_frames - 1) / (target_frames - 1)
        out = array("f", [0.0]) * (target_frames * self.channels)
        for c in range(self.channels):
            src = audio[c::self.channels]
            for t in range(target_frames):
                pos = t * scale
                idx = int(pos)
                frac = pos - idx
                if idx + 1 < n_frames:
                    val = src[idx] + (src[idx + 1] - src[idx]) * frac
                else:
                    val = src[idx]
                out[t * self.channels + c] = val
        return out

    def _encode_wav(self, audio: array) -> bytes:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(self.channels)
            wf.setsampwidth(self._wav_sample_width)
            wf.setframerate(self._target_rate)
            if self._wav_sample_width == 4:
                wf.writeframes(audio.tobytes())
            else:
                raw = array("h", (
                    int(s * 32767.0) if -1.0 <= s <= 1.0
                    else (-32768 if s < -1.0 else 32767)
                    for s in audio
                ))
                wf.writeframes(raw.tobytes())
        return buf.getvalue()

    # ── buffer reset ────────────────────────────────────────────────

    def _reset_buffers(self):
        if has_c():
            self._prealloc(self._prealloc_sec)

    # ── cleanup ─────────────────────────────────────────────────────

    def close(self):
        if self._reset_timer:
            self._reset_timer.cancel()
            self._reset_timer = None
        if self._stream is not None:
            self._stream.close()
