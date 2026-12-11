# PortAudio Error

## Symptom

On Linux, you may see an error like:

```
PortAudio error: No devices found
```
or
```
Cannot open device
```

## Fix

Install the PortAudio library:

```bash
sudo apt-get install libportaudio2
```

If you're using a virtual environment (created by `scripts/setup.sh`),
reactivate it after installing:

```bash
source venv-stt-flow/bin/activate
```

The `sounddevice` library needs `libportaudio2` to communicate with your
audio hardware. This package is usually already installed on desktop Linux
systems, but may be missing on minimal installations or some Raspberry Pi
OS setups.
