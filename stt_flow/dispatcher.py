import logging
import re

import httpx

from .llm_clients import LLMClient
from .llm_clients.models import PromptConfig


# Matches a path segment: key name (anything except . [ ] ) plus optional
# numeric index in brackets, e.g. ``my-key[0]``.
_SEGMENT_RE = re.compile(r"^([^.[\]]+)(?:\[(\d+)\])?$")

_log = logging.getLogger("stt-flow")


def _extract_field(data: object, path: str) -> object:
    """Walk *data* following a dot-separated *path*.

    Segments can contain any character except ``.``, ``[``, ``]``.
    Append ``[N]`` to index into an array, e.g.
    ``results[0].alternatives[0].text``.

    An empty path returns *data* unchanged — this is how bare-string
    responses are handled (the caller normalises ``"."`` to ``""``).
    """
    if not path:
        return data
    for segment in path.split("."):
        m = _SEGMENT_RE.match(segment)
        if not m:
            raise ValueError(f"Invalid path segment: {segment!r}")
        key = m.group(1)
        idx = m.group(2)
        if isinstance(data, dict):
            try:
                data = data[key]
            except KeyError:
                raise KeyError(
                    f"Key {key!r} not found — available keys: {sorted(data)}"
                )
        else:
            raise TypeError(
                f"Expected dict at {key!r} but got {type(data).__name__}"
            )
        if idx is not None:
            try:
                data = data[int(idx)]
            except IndexError:
                raise IndexError(
                    f"Index {idx} out of range — "
                    f"array has {len(data)} element(s)"
                )
    return data


class Dispatcher:
    def __init__(
        self,
        stt_url: str = "http://127.0.0.1:8050/transcribe",
        stt_response_format: str = "text",
        stt_field_name: str = "audio",
        stt_file_name: str = "audio.wav",
        stt_mime_type: str = "audio/wav",
        stt_timeout: float = 300.0,
        stt_max_retries: int = 0,
        stt_api_key: str = "",
        llm_enabled: bool = False,
        llm_client: LLMClient | None = None,
        llm_max_retries: int = 0,
        llm_fallback_paste: bool = True,
    ):
        self.stt_url = stt_url
        self.stt_response_format = stt_response_format
        self.stt_field_name = stt_field_name
        self.stt_file_name = stt_file_name
        self.stt_mime_type = stt_mime_type
        self.stt_timeout = stt_timeout
        self.stt_max_retries = stt_max_retries
        self.stt_api_key = stt_api_key
        self.llm_enabled = llm_enabled
        self._llm_client = llm_client
        self.llm_max_retries = llm_max_retries
        self.llm_fallback_paste = llm_fallback_paste
        self._http = httpx.Client()
        if llm_client is not None:
            llm_client.http_client = self._http

    def transcribe(self, audio_bytes: bytes) -> str:
        last_error: Exception | None = None
        timeout = self.stt_timeout
        for attempt in range(1 + self.stt_max_retries):
            try:
                _headers = {}
                if self.stt_api_key:
                    _headers["Authorization"] = f"Bearer {self.stt_api_key}"
                resp = self._http.post(
                    self.stt_url,
                    headers=_headers or None,
                    files={
                        self.stt_field_name: (
                            self.stt_file_name,
                            audio_bytes,
                            self.stt_mime_type,
                        )
                    },
                    timeout=timeout,
                )
                resp.raise_for_status()
                result = _extract_field(resp.json(), self.stt_response_format)
                if not isinstance(result, str):
                    raise TypeError(
                        f"Transcription result is {type(result).__name__}, expected str"
                    )
                return result
            except Exception as e:
                last_error = e
                if attempt < self.stt_max_retries:
                    _log.warning(
                        "STT attempt %d/%d failed: %s. Retrying with %.0fs timeout …",
                        attempt + 1, 1 + self.stt_max_retries, e, timeout * 2,
                    )
                    timeout *= 2
        raise last_error  # type: ignore[union-attr]

    def clean(self, text: str, config: PromptConfig | None = None) -> str:
        if not self.llm_enabled or not text.strip():
            return text
        last_error: Exception | None = None
        timeout: float | None = None
        for attempt in range(1 + self.llm_max_retries):
            try:
                return self._llm_client.clean(text, config, timeout=timeout)
            except Exception as e:
                last_error = e
                if attempt < self.llm_max_retries:
                    next_t = (timeout or self._llm_client.timeout) * 2
                    _log.warning(
                        "LLM attempt %d/%d failed: %s. Retrying with %.0fs timeout …",
                        attempt + 1, 1 + self.llm_max_retries, e, next_t,
                    )
                    timeout = next_t
        if self.llm_fallback_paste:
            _log.warning(
                "LLM failed after %d attempt(s): %s. Pasting raw transcript.",
                1 + self.llm_max_retries, last_error,
            )
            return text
        raise last_error  # type: ignore[union-attr]

    def enable_llm(self, llm_client: LLMClient):
        """Wire in an LLM client at runtime (used by F10 lazy init)."""
        if self._llm_client is not None:
            return
        self._llm_client = llm_client
        self.llm_enabled = True
        llm_client.http_client = self._http

    def close(self):
        self._http.close()
