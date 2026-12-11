"""Cross-platform custom typing backend.

Lets users pipe transcript text through any command via
``custom_typer_command`` in config.
"""

import logging
import subprocess

log = logging.getLogger(__name__)


def type_custom(text: str):
    """Type *text* using a user-configured custom command."""
    try:
        from .. import config as _cfg_mod
        template = _cfg_mod.load().get("custom_typer_command", "")
    except Exception:
        template = ""
    if not template:
        log.warning("custom_typer_command not set in config")
        raise FileNotFoundError("custom_typer_command not configured")
    cmd_str = template.replace("{text}", text)
    log.debug("Custom typer: %s", cmd_str[:120])
    try:
        subprocess.run(cmd_str, shell=True, check=True, capture_output=True)
    except subprocess.CalledProcessError as exc:
        stderr = exc.stderr.decode().strip() if exc.stderr else ""
        if stderr:
            log.debug("Custom typer failed: %s", stderr)
        raise
