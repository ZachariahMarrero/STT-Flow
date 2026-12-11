import json
import threading
from datetime import datetime
from pathlib import Path


_VALID_ARTIFACTS = frozenset({"audio", "transcript", "llm", "metadata"})


class HistoryLogger:
    def __init__(self, base_dir: Path, include: list[str]):
        self.base_dir = base_dir / "history"
        self.include = [k for k in include if k in _VALID_ARTIFACTS]

    def save_async(
        self,
        *,
        audio_bytes: bytes | None = None,
        raw_transcript: str = "",
        stt_url: str = "",
        mic_info: dict | None = None,
        llm_text: str | None = None,
        llm_metadata: dict | None = None,
    ):
        threading.Thread(
            target=self._save,
            kwargs=dict(
                audio_bytes=audio_bytes,
                raw_transcript=raw_transcript,
                stt_url=stt_url,
                mic_info=mic_info or {},
                llm_text=llm_text,
                llm_metadata=llm_metadata or {},
            ),
            daemon=True,
        ).start()

    def _save(
        self,
        audio_bytes: bytes | None,
        raw_transcript: str,
        stt_url: str,
        mic_info: dict,
        llm_text: str | None,
        llm_metadata: dict,
    ):
        ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        session = self.base_dir / ts
        session.mkdir(parents=True, exist_ok=True)

        inc = self.include

        if "audio" in inc and audio_bytes:
            (session / "audio.wav").write_bytes(audio_bytes)

        if "transcript" in inc:
            (session / "stt_transcript.txt").write_text(raw_transcript)

        if "llm" in inc and llm_text is not None:
            (session / "llm_response.txt").write_text(llm_text)
            if llm_metadata:
                (session / "llm_metadata.json").write_text(
                    json.dumps(llm_metadata, indent=2, default=str)
                )

        if "metadata" in inc:
            meta = {
                "timestamp": ts,
                "stt_url": stt_url,
                "mic": mic_info,
                "history_include": inc,
            }
            (session / "metadata.json").write_text(
                json.dumps(meta, indent=2, default=str)
            )
