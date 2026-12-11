from dataclasses import dataclass, field


@dataclass
class PromptConfig:
    name: str
    slug: str
    description: str = ""
    system_prompt: str = ""
    user_template: str = "{text}"
    temperature: float = 0.3
    max_tokens: int = 2048
    model: str | None = None
