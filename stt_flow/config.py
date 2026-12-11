import json
import os
import sys
from pathlib import Path

from dotenv import dotenv_values, load_dotenv, set_key as dotenv_set_key

# Keys that can be stored in .env instead of config.json
_ENV_OVERRIDES = {
    "LLM_API_KEY": "llm_api_key",
    "LLM_BASE_URL": "llm_base_url",
    "LLM_MODEL": "llm_model",
    "STT_API_KEY": "stt_api_key",
}

# Track whether we've already loaded .env for a given path
_env_loaded: set[int] = set()

DEFAULT_CONFIG = {
    "hotkey": "",
    "pause_key": "f5",
    "stt_url": "http://127.0.0.1:8050/transcribe",
    "stt_timeout": 300.0,
    "stt_max_retries": 0,
    "stt_response_format": "",
    "stt_response_format_file": "",
    "stt_field_name": "audio",
    "stt_file_name": "audio.wav",
    "stt_mime_type": "audio/wav",
    "min_audio_bytes": 4096,
    "pre_roll_ms": 200,
    "audio_resampling_prealloc_c_buffer_sec": 30,
    "audio_prealloc_idle_timeout_sec": 300,
    "post_pad_sec": 0.25,
    "wav_sample_width": 2,
    "hotkey_backend": "auto",
    "sample_rate": 16000,
    "channels": 1,
    "chunk_duration": 0.5,
    "device_index": "",
    "device_name": "",
    "portaudio_lib_path": "",
    "llm_provider": "openai_compatible",
    "llm_enabled": False,
    "llm_base_url": "http://127.0.0.1:11434/v1",
    "llm_timeout": 60.0,
    "llm_api_key": "",
    "llm_model": "llama3.2",
    "llm_endpoint_path": "",
    "llm_auth_header": "",
    "llm_auth_value_template": "",
    "llm_api_version": "",
    "llm_max_retries": 0,
    "llm_fallback_paste": True,
    "prompts_dir": "",
    "active_prompt": "clean_up_stt_flow_default",
    "toggle_mode": False,
    "clipboard_free": True,
    "preserve_clipboard": False,
    "hotkey_settle_sec": 0.15,
    "clipboard_delay_sec": 0.05,
    "type_text_batch_size": 1024,
    "type_text_batch_delay": 0.0,
    "paste_method": "auto",
    "linux_type_backend": "",
    "paste_enabled": True,
    "x11_release_timeout_ms": 10,
    "x11_physmod_poll_ms": 20,
    "wayland_chord_window_ms": 150,
    "wayland_prompt_reload_key": "",
    "wayland_wayfire_repeat_delay_ms": 400,
    "wayland_wayfire_repeat_rate_hz": 40,
    "wayland_wayfire_overwrite_repeat": False,
    "wayland_repeat_rate_hz": 25,
    "wayland_wayfire_repeat_margin_ms": 60,
    "wayland_portal_timeout_ms": 50,
    "wayland_portal_v2_editor_timeout_s": 120,
    "wayland_wayfire_command_xml": "",
    "wayland_labwc_repeat_debounce_ms": -1,
    "wayland_labwc_repeat_rate": -1,
    "wayland_labwc_overwrite_repeat": False,
    "wayland_labwc_repeat_delay_ms": -1,
    "wayland_labwc_overwrite_repeat_delay": False,
    "wayland_labwc_initial_delay_margin_ms": 50,
    "wayland_backend": "",
    "dbus_only_caps": "press,repeatable",
    "dbus_only_repeat_delay_ms": 500,
    "dbus_only_repeat_interval_ms": 30,
    "wayland_gnome_repeat_delay_ms": -1,
    "wayland_gnome_repeat_interval_ms": -1,
    "wayland_gnome_repeat_tolerance_ms": -1,
    "wayland_globalshortcuts_startup_reconciliation_enabled": True,
    "wayland_globalshortcuts_startup_auto_reconfigure": True,
    "wayland_globalshortcuts_v2_use_portal_editor": False,
    "wayland_create_desktop_entry_file": True,
    "wayland_portal_app_id": "org.sttflow.STTFlow",
    "use_globalshortcuts_when_available": True,
    "registered_shortcuts": [],
    "hotkey_detection_timeout_s": 30,
    "wayland_globalshortcuts_exit_on_sync_failure": False,
    "wayland_globalshortcuts_trigger_template": "",
    "wayland_globalshortcuts_trigger_placeholder": "{key}",
    "wayland_globalshortcuts_reconfigure_delay_ms": 500,
    "wayland_globalshortcuts_strict_trigger_matching": False,
    "history_enabled": False,
    "history_dir": "",
    "history_include": ["transcript"],
    "env_file_path": "",
    "preferred_ip_stack": "",
    "transcript_display_length": 80,
    "custom_typer_command": "",
}

def _exe_dir() -> Path:
    is_compiled = getattr(sys, "frozen", False) or hasattr(sys, "_MEIPASS")
    if is_compiled:
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def _platform_config_dir() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("APPDATA")
        if base:
            return Path(base) / "stt-flow"
    elif sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "stt-flow"
    else:
        xdg = os.environ.get("XDG_CONFIG_HOME")
        if xdg:
            return Path(xdg) / "stt-flow"
        return Path.home() / ".config" / "stt-flow"
    return _exe_dir()


def get_path(custom: str | None = None) -> Path:
    if custom:
        p = Path(custom).resolve()
        if p.is_dir():
            p = p / "config.json"
        return p
    return _platform_config_dir() / "config.json"


def env_path(custom: str | None = None) -> Path:
    """Path to the .env file, always alongside config.json."""
    return get_path(custom).parent / ".env"


def _load_env_file(custom: str | None = None):
    """Load .env from the config directory (once per path)."""
    ep = env_path(custom)
    key = id(ep)
    if key not in _env_loaded:
        if ep.exists():
            load_dotenv(ep)
        _env_loaded.add(key)


def load(custom: str | None = None) -> dict:
    _load_env_file(custom)
    path = get_path(custom)
    if path.exists():
        cfg = {**DEFAULT_CONFIG, **json.loads(path.read_text())}
    else:
        cfg = dict(DEFAULT_CONFIG)

    # Custom .env path from config (loaded after config so the key is available).
    env_override = cfg.get("env_file_path", "")
    if env_override:
        ep = Path(env_override).expanduser().resolve()
        if ep.exists():
            load_dotenv(ep)

    # Environment variable overrides (from .env or system env)
    for env_key, cfg_key in _ENV_OVERRIDES.items():
        val = os.environ.get(env_key)
        if val is not None and val.strip():
            cfg[cfg_key] = val.strip()

    return cfg


def set_env(key: str, value: str, custom: str | None = None):
    """Set a key in the .env file alongside config.json."""
    valid = {v: k for k, v in _ENV_OVERRIDES.items()}
    if key not in valid:
        raise ValueError(
            f"Unknown env key: {key!r}.\n"
            f"Valid keys: {', '.join(sorted(valid))}"
        )
    env_key = valid[key]
    ep = env_path(custom)
    ep.parent.mkdir(parents=True, exist_ok=True)
    dotenv_set_key(str(ep), env_key, value)
    # Also set in the current process so it takes effect immediately
    os.environ[env_key] = value


def save(cfg: dict, custom: str | None = None):
    path = get_path(custom)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg, indent=2))


def _resolve_config_path(custom: str | None = None) -> Path:
    if custom:
        return Path(custom).resolve()
    return get_path()


def prompts_dir_path(custom: str | None = None) -> Path:
    cfg = load(custom=custom)
    explicit = cfg.get("prompts_dir")
    if explicit:
        return Path(explicit).resolve()
    cfg_path = get_path(custom)
    return cfg_path.parent / "prompts"


def ensure(custom: str | None = None):
    if custom:
        return load(custom=custom)
    path = get_path()
    if not path.exists():
        save(DEFAULT_CONFIG)
    return load()


def set_key(key: str, value: str, custom: str | None = None):
    if key not in DEFAULT_CONFIG:
        valid = "\n  ".join(sorted(DEFAULT_CONFIG))
        raise ValueError(
            f"Unknown config key: {key!r}.\n"
            f"Valid keys:\n  {valid}"
        )
    path = _resolve_config_path(custom)
    cfg = load(custom=str(path))
    typed = _coerce(key, value, cfg.get(key))
    cfg[key] = typed
    save(cfg, custom=str(path))
    return cfg


def _coerce(key: str, value: str, current):
    import json as _json
    default = DEFAULT_CONFIG.get(key, current)
    if isinstance(default, bool):
        return value.lower() in ("true", "1", "yes")
    if isinstance(default, int):
        return int(value) if value.strip() else None
    if isinstance(default, float):
        return float(value) if value.strip() else None
    if isinstance(default, list):
        if value.strip().startswith("["):
            try:
                return _json.loads(value)
            except _json.JSONDecodeError:
                pass
        return [item.strip() for item in value.split(",") if item.strip()]
    return value
