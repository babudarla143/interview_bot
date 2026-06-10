from __future__ import annotations

import os
import asyncio
from dataclasses import dataclass, field
from typing import Any, List

from groq import Groq
from dotenv import load_dotenv

load_dotenv()


@dataclass
class MCPMessage:
    role: str
    content: str


@dataclass
class MCPContext:
    system: str | None = None
    messages: List[MCPMessage] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def append_system(self, content: str) -> None:
        if self.system:
            self.system = f"{self.system}\n\n{content}"
        else:
            self.system = content

    def append_user(self, content: str) -> None:
        self.messages.append(MCPMessage(role="user", content=content))

    def append_assistant(self, content: str) -> None:
        self.messages.append(MCPMessage(role="assistant", content=content))

    def to_payload(self) -> List[dict[str, str]]:
        payload: List[dict[str, str]] = []
        if self.system:
            payload.append({"role": "system", "content": self.system})
        payload.extend(
            {"role": message.role, "content": message.content}
            for message in self.messages
        )
        return payload

    def prune(self, max_messages: int = 20) -> None:
        if len(self.messages) > max_messages:
            self.messages = self.messages[-max_messages:]


class MCPClient:
    def __init__(self, model: str = "llama-3.3-70b-versatile", api_key: str | None = None):
        self.model = model
        self.api_key = api_key or os.getenv("GROK_APIKEY")
        self.client = Groq(api_key=self.api_key)

    async def generate(self, context: MCPContext, temperature: float = 0.5, max_tokens: int = 100) -> Any:
        loop = asyncio.get_running_loop()

        def sync_request() -> Any:
            return self.client.chat.completions.create(
                model=self.model,
                messages=context.to_payload(),
                temperature=temperature,
                max_tokens=max_tokens,
            )

        response = await loop.run_in_executor(None, sync_request)
        return response

    async def generate_text(self, context: MCPContext, temperature: float = 0.5, max_tokens: int = 100) -> str:
        response = await self.generate(context, temperature=temperature, max_tokens=max_tokens)
        return response.choices[0].message.content.strip()
