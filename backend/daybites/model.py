"""OpenAI-compatible transport and deterministic replay. Neither reads environment files."""

import json
import os
from typing import Literal, Protocol

import httpx
from pydantic import BaseModel, Field, SecretStr, ValidationError


class ModelError(Exception):
    pass


class Function(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    arguments: str = Field(max_length=10000)


class Call(BaseModel):
    id: str = Field(min_length=1, max_length=150)
    type: Literal["function"] = "function"
    function: Function


class Message(BaseModel):
    content: str | None = None
    tool_calls: list[Call] | None = None


class Usage(BaseModel):
    prompt_tokens: int | None = Field(None, strict=True, ge=0, le=2**53 - 1)
    completion_tokens: int | None = Field(None, strict=True, ge=0, le=2**53 - 1)
    prompt_cache_hit_tokens: int | None = None
    prompt_tokens_details: dict | None = None


class Response(BaseModel):
    stage: (
        Literal[
            "meal",
            "import",
            "audit",
            "split",
            "verifyLabel",
            "supplement",
            "revision",
            "photoReview",
            "mealPlan",
        ]
        | None
    ) = None
    message: Message
    usage: Usage | None = None


class Model(Protocol):
    async def generate(
        self, stage: str, messages: list[dict], tools: list[dict], limit: int
    ) -> Response: ...


class Replay:
    def __init__(self, steps: list[Response]):
        self.steps = iter(steps)
        self.pending = next(self.steps, None)

    async def generate(self, stage, messages, tools, limit):
        step = self.pending
        if step is None:
            raise ModelError("replay exhausted")
        # Phase-one fixtures omit the stage for meal / audit only.
        if step.stage != stage and not (
            step.stage is None and stage in ("meal", "audit")
        ):
            raise ModelError("unexpected replay stage")
        self.pending = next(self.steps, None)
        return step

    def check(self):
        if self.pending is not None:
            raise ModelError("unused response")


Provider = Literal["openai", "deepseek", "paratera"]
ENDPOINTS = {
    "openai": "https://api.openai.com/v1/chat/completions",
    "deepseek": "https://api.deepseek.com/chat/completions",
    "paratera": "https://llmapi.paratera.com/v1/chat/completions",
}


class ChatModel:
    """Explicit opt-in at the composition root; transport injection for offline tests."""

    def __init__(
        self,
        model: str,
        key: SecretStr,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        provider: Provider,
    ):
        if provider not in ENDPOINTS or not model or not key.get_secret_value():
            raise ValueError("missing model configuration")
        self.model = model
        self.key = key
        self.transport = transport
        self.provider = provider

    async def generate(self, stage, messages, tools, limit):
        payload = {
            "model": self.model,
            "messages": messages,
        }
        if self.provider == "openai":
            payload["max_completion_tokens"] = limit
        else:
            payload["thinking"] = {"type": "disabled"}
            payload["temperature"] = 0 if stage == "import" else 0.1
            payload["max_tokens"] = limit
        if tools:
            payload["tools"] = tools
        async with httpx.AsyncClient(
            transport=self.transport,
            follow_redirects=False,
            trust_env=False,
            proxy=os.getenv("DAYBITES_PY_PROXY"),
            timeout=70,
        ) as client:
            try:
                res = await client.post(
                    ENDPOINTS[self.provider],
                    headers={"Authorization": "Bearer " + self.key.get_secret_value()},
                    json=payload,
                )
                res.raise_for_status()
                body = res.json()
                return Response(
                    message=body["choices"][0]["message"], usage=body.get("usage")
                )
            except (
                httpx.HTTPError,
                KeyError,
                IndexError,
                TypeError,
                ValidationError,
                json.JSONDecodeError,
            ):
                raise ModelError("model request failed") from None
