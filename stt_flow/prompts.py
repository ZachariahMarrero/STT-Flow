import json
import logging
import re
from pathlib import Path

from .llm_clients.models import PromptConfig

logger = logging.getLogger("stt-flow.prompts")

DEFAULT_CLEANUP_NAME = "Clean Up"
DEFAULT_CLEANUP_SLUG = "clean_up_stt_flow_default"
DEFAULT_CLEANUP_DESC = "Clean up speech-to-text output"
DEFAULT_CLEANUP_SYSTEM = (
    "Clean up the following speech-to-text output. "
    "Remove filler words (um, uh, like, you know), "
    "fix punctuation and capitalization, "
    "and make it read as polished text. "
    "Preserve all substantive content. "
    "Output only the cleaned text, no preamble."
)
DEFAULT_USER_TEMPLATE = "{text}"
DEFAULT_CLEANUP_PARAMS = {
    "temperature": 0.3,
    "max_tokens": 2048,
    "model": None,
}


def _slugify(name: str) -> str:
    slug = name.lower().strip()
    slug = re.sub(r"[^a-z0-9_ ]", "", slug)
    slug = re.sub(r"\s+", "_", slug)
    slug = slug.strip("_")
    return slug or "unnamed"


class PromptRegistry:
    def __init__(self, prompts_dir: Path):
        self.prompts_dir = prompts_dir

    def ensure_defaults(self):
        if not self.prompts_dir.exists():
            self._create_default()

    def list(self) -> list[PromptConfig]:
        if not self.prompts_dir.exists():
            return []
        prompts = []
        for entry in sorted(self.prompts_dir.iterdir()):
            if entry.is_dir() and self._is_valid(entry):
                cfg = self._load(entry)
                if cfg:
                    prompts.append(cfg)
        return prompts

    def get(self, slug: str) -> PromptConfig | None:
        entry = self.prompts_dir / slug
        if entry.is_dir():
            return self._load(entry)
        return None

    def create(
        self,
        name: str,
        system_prompt: str,
        user_template: str = DEFAULT_USER_TEMPLATE,
        description: str = "",
        params: dict | None = None,
        slug: str | None = None,
    ) -> PromptConfig:
        slug = slug or self._unique_slug(name)
        params = params or {}
        entry = self.prompts_dir / slug
        entry.mkdir(parents=True, exist_ok=False)

        metadata = {
            "name": name,
            "description": description,
        }

        (entry / "metadata.json").write_text(json.dumps(metadata, indent=2))
        (entry / "system.txt").write_text(system_prompt)
        (entry / "user_prompt.txt").write_text(user_template)
        (entry / "llm_generation_params.json").write_text(
            json.dumps(params, indent=2)
        )

        return self._load(entry)

    def recreate_default(self):
        self.prompts_dir.mkdir(parents=True, exist_ok=True)
        self.delete(DEFAULT_CLEANUP_SLUG)
        self._create_default()

    def delete(self, slug: str) -> bool:
        entry = self.prompts_dir / slug
        if not entry.is_dir():
            return False
        import shutil
        shutil.rmtree(entry)
        return True

    def _unique_slug(self, name: str) -> str:
        slug = _slugify(name)
        if not (self.prompts_dir / slug).exists():
            return slug
        raise ValueError(
            f"A prompt with slug '{slug}' already exists. "
            f"Try using a different display name."
        )

    def _create_default(self):
        self.create(
            name=DEFAULT_CLEANUP_NAME,
            system_prompt=DEFAULT_CLEANUP_SYSTEM,
            description=DEFAULT_CLEANUP_DESC,
            params=dict(DEFAULT_CLEANUP_PARAMS),
            slug=DEFAULT_CLEANUP_SLUG,
        )
        logger.info(
            "Created default prompt '%s' (%s) in %s",
            DEFAULT_CLEANUP_NAME,
            DEFAULT_CLEANUP_SLUG,
            self.prompts_dir,
        )

    def _is_valid(self, entry: Path) -> bool:
        has_txt = (entry / "system.txt").is_file() and (entry / "user_prompt.txt").is_file()
        has_json = (entry / "llm_generation_params.json").is_file()
        return has_txt and has_json

    def _load(self, entry: Path) -> PromptConfig | None:
        slug = entry.name
        system_file = entry / "system.txt"
        template_file = entry / "user_prompt.txt"
        meta_file = entry / "metadata.json"
        params_file = entry / "llm_generation_params.json"

        if not system_file.is_file() or not template_file.is_file():
            return None

        system_prompt = system_file.read_text()
        user_template = template_file.read_text()

        name = slug
        description = ""
        if meta_file.is_file():
            try:
                meta = json.loads(meta_file.read_text())
                name = meta.get("name", slug)
                description = meta.get("description", "")
            except (json.JSONDecodeError, OSError) as e:
                logger.warning("Could not load %s: %s", meta_file, e)

        params = {}
        if params_file.is_file():
            try:
                params = json.loads(params_file.read_text())
            except (json.JSONDecodeError, OSError) as e:
                logger.warning("Could not load %s: %s", params_file, e)

        return PromptConfig(
            name=name,
            slug=slug,
            description=description,
            system_prompt=system_prompt,
            user_template=user_template,
            temperature=params.get("temperature", 0.3),
            max_tokens=params.get("max_tokens", 2048),
            model=params.get("model"),
        )
