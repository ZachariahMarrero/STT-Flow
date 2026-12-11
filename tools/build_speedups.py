import argparse
import platform
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).parent
PROJECT = HERE.parent
DEFAULT_SRC = PROJECT / "stt_flow" / "_speedups_fast.c"

PROFILES = {
    "safe": {
        "desc": "Portable; runs on any CPU in the target family",
        "flags": ["-O2", "-shared"],
    },
    "native": {
        "desc": "Optimized for YOUR machine's CPU (AVX2/AVX-512, etc.); not portable",
        "flags": ["-O3", "-march=native", "-ffast-math", "-flto", "-shared"],
    },
}

system = platform.system()
machine = platform.machine().lower()

if system == "Windows":
    suffix = ".dll"
    posix_flags = []
elif system == "Darwin":
    suffix = ".dylib"
    posix_flags = []
else:
    suffix = ".so"
    posix_flags = ["-fPIC"]

parser = argparse.ArgumentParser(description="Build C speedups for stt-flow")
parser.add_argument("profile", nargs="?", default="safe",
                    choices=list(PROFILES) + ["custom"],
                    help="Build profile (default: safe)")
parser.add_argument("--cc", default="gcc", help="C compiler (default: gcc)")
parser.add_argument("--flags", help="Custom compiler flags (used with profile=custom)")
parser.add_argument("--source", default=str(DEFAULT_SRC),
                    help="C source file (default: stt_flow/_speedups_fast.c)")
parser.add_argument("--outdir", default=str(DEFAULT_SRC.parent),
                    help="Output directory (default: same as source)")
args = parser.parse_args()

c_src = Path(args.source)
out_dir = Path(args.outdir)

if not c_src.exists():
    print(f"  [!!]   source not found: {c_src}")
    sys.exit(1)

base = c_src.stem  # e.g. "_speedups" or "_speedups_fast"

if args.profile == "custom":
    if not args.flags:
        print("  [!!]   --flags is required with profile=custom")
        sys.exit(1)
    tag = "custom"
    flags = args.flags.split()
    lib_name = f"{base}_{tag}_{system.lower()}_{machine}{suffix}"
else:
    info = PROFILES[args.profile]
    tag = args.profile
    flags = info["flags"]
    lib_name = f"{base}_{tag}_{system.lower()}_{machine}{suffix}"

lib_path = out_dir / lib_name
cmd = [args.cc] + flags + posix_flags + ["-o", str(lib_path), str(c_src)]

print(f"  source:  {c_src}")
print(f"  profile: {args.profile}")
print(f"  target:  {lib_name}")
print(f"  cc:      {args.cc}")
print(f"  flags:   {' '.join(flags + posix_flags)}")
print()

try:
    subprocess.run(cmd, check=True)

    # Strip debug symbols (safe, only removes names — not needed at runtime)
    try:
        strip_cmd = ["strip", "--strip-unneeded", str(lib_path)]
        subprocess.run(strip_cmd, check=True, capture_output=True)
    except FileNotFoundError:
        print("  [..]    'strip' not found — skipping (installing binutils can reduce binary size)")
    except Exception:
        pass

    size = lib_path.stat().st_size
    print(f"  [ok]    {lib_name}  ({size / 1024:.1f} KB)")
except FileNotFoundError:
    print(f"  [!!]    '{args.cc}' not found — install GCC/MSVC")
    print(f"          Or compile manually:\n\n    {' '.join(cmd)}\n")
    sys.exit(1)
except subprocess.CalledProcessError as e:
    print(f"  [!!]    compilation failed: {e}")
    sys.exit(1)
