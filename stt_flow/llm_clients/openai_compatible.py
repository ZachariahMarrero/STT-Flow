import httpx

from . import LLMClient
from .models import PromptConfig


class OpenAICompatibleClient(LLMClient):
    @property
    def _endpoint(self) -> str:
        if self.endpoint_path:
            return f"{self.base_url}/{self.endpoint_path.lstrip('/')}"
        return f"{self.base_url}/chat/completions"

    def _set_auth(self, headers: dict):
        if self.auth_header and self.auth_value_template:
            headers[self.auth_header] = self.auth_value_template.format(self.api_key)
        elif self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

    def clean(self, text: str, config: PromptConfig, timeout: float | None = None) -> str:
        headers = {"Content-Type": "application/json"}
        self._set_auth(headers)

        model = config.model or self.model
        t = self.timeout if timeout is None else timeout

        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": config.system_prompt},
                {"role": "user", "content": config.user_template.format(text=text)},
            ],
            "temperature": config.temperature,
            "max_tokens": config.max_tokens,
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
        return resp.json()["choices"][0]["message"]["content"].strip()
