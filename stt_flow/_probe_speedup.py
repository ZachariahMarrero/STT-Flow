"""
Probe a C speedup library to verify it works on this CPU.
Can be run as a script or imported as a module.

As a script:
    python _probe_speedup.py <profile>
Returns exit code 0 if OK, 1 if not.

As a module:
    from stt_flow._probe_speedup import probe
    ok = probe("native")
"""
import platform
import sys
from pathlib import Path


def probe(profile: str) -> bool:
    system = platform.system().lower()
    machine = platform.machine().lower()
    here = Path(__file__).resolve().parent
    exts = [".dll"] if system == "windows" else [".so"] if system == "linux" else [".dylib", ".so"]
    tag = f"_{profile}_" if profile else "_"

    for prefix in ["_speedups_fast", "_speedups"]:
        for ext in exts:
            p = here / f"{prefix}{tag}{system}_{machine}{ext}"
            if p.exists():
                import cffi
                try:
                    ffi = cffi.FFI()
                    ffi.cdef("void resample(float *out, const float *src, int n_frames, int target_frames, int channels);")
                    clib = ffi.dlopen(str(p))
                    from array import array
                    src = array("f", [0.0]) * 2
                    out = array("f", [0.0])
                    clib.resample(
                        ffi.from_buffer("float[]", src),
                        ffi.from_buffer("float[]", out),
                        1, 1, 1,
                    )
                except Exception:
                    return False
                return True
    return False


if __name__ == "__main__":
    sys.exit(0 if probe(sys.argv[1]) else 1)
