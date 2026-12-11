import httpx

from . import LLMClient
from .models import PromptConfig


class AnthropicClient(LLMClient):
    @property
    def _endpoint(self) -> str:
        if self.endpoint_path:
            return f"{self.base_url}/{self.endpoint_path.lstrip('/')}"
        return f"{self.base_url}/messages"

    def _set_auth(self, headers: dict):
        if self.auth_header and self.auth_value_template:
            headers[self.auth_header] = self.auth_value_template.format(self.api_key)
        else:
            headers["x-api-key"] = self.api_key

    def clean(self, text: str, config: PromptConfig, timeout: float | None = None) -> str:
        headers = {
            "Content-Type": "application/json",
            "anthropic-version": self.api_version or "2023-06-01",
        }
        self._set_auth(headers)

        model = config.model or self.model
        t = self.timeout if timeout is None else timeout

        payload = {
            "model": model,
            "max_tokens": config.max_tokens,
            "temperature": config.temperature,
            "system": config.system_prompt,
            "messages": [
                {"role": "user", "content": config.user_template.format(text=text)},
            ],
        }

        if self.http_client is not None:
            resp = self.http_client.post(
                self._endpoint,
                headers=headers,
                json=payload,
                timeout=t,
            )
        else:
            with httpx.Client(timeout=t) as client:
                resp = client.post(
                    self._endpoint,
                    headers=headers,
                    json=payload,
                )
        resp.raise_for_status()
        blocks = resp.json()["content"]
        for block in reversed(blocks):
            if block.get("type") == "text":
                return block["text"].strip()
        raise ValueError(
            "No text block found in Anthropic response — "
            f"got block types: {[b.get('type') for b in blocks]}"
        )
