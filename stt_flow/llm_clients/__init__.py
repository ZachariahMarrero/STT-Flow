import httpx
from abc import ABC, abstractmethod

from .models import PromptConfig


class LLMClient(ABC):
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = 60.0,
        endpoint_path: str = "",
        auth_header: str = "",
        auth_value_template: str = "",
        api_version: str = "",
    ):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.endpoint_path = endpoint_path
        self.auth_header = auth_header
        self.auth_value_template = auth_value_template
        self.api_version = api_version
        self.http_client: httpx.Client | None = None

    @abstractmethod
    def clean(self, text: str, config: PromptConfig, timeout: float | None = None) -> str:
        ...


def create_llm_client(config: dict) -> LLMClient:
    provider = config.get("llm_provider", "openai_compatible")
    base_url = config.get("llm_base_url", "http://127.0.0.1:11434/v1")
    api_key = config.get("llm_api_key", "")
    model = config.get("llm_model", "llama3.2")
    timeout = config.get("llm_timeout", 60.0)
    endpoint_path = config.get("llm_endpoint_path", "")
    auth_header = config.get("llm_auth_header", "")
    auth_value_template = config.get("llm_auth_value_template", "")
    api_version = config.get("llm_api_version", "")

    if provider == "openai_compatible":
        from .openai_compatible import OpenAICompatibleClient
        return OpenAICompatibleClient(
            base_url, api_key, model,
            timeout=timeout,
            endpoint_path=endpoint_path,
            auth_header=auth_header,
            auth_value_template=auth_value_template,
        )
    elif provider == "anthropic":
        from .anthropic import AnthropicClient
        return AnthropicClient(
            base_url, api_key, model,
            timeout=timeout,
            endpoint_path=endpoint_path,
            auth_header=auth_header,
            auth_value_template=auth_value_template,
            api_version=api_version,
        )

    raise ValueError(f"Unknown LLM provider: {provider}")
