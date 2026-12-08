"""Minimal OpenAI-compatible chat client. Talks to the gateway, never to a vendor SDK."""
from __future__ import annotations

import json
import re

import httpx

from .config import Config


class LLM:
    def __init__(self, cfg: Config, timeout: float = 1800):
        self.cfg = cfg
        self.client = httpx.Client(timeout=timeout)

    def chat(self, role: str, messages: list[dict], temperature: float = 0.2,
             max_tokens: int = 8192) -> str:
        model = self.cfg.role_model(role)
        r = self.client.post(
            f"{self.cfg.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {self.cfg.api_key}"},
            json={"model": model, "messages": messages,
                  "temperature": temperature, "max_tokens": max_tokens},
        )
        r.raise_for_status()
        msg = r.json()["choices"][0]["message"]
        return (msg.get("content") or "").strip()

    def chat_json(self, role: str, messages: list[dict], **kw) -> dict:
        """Ask for JSON and parse it leniently (models love ```json fences)."""
        text = self.chat(role, messages, **kw)
        return parse_json(text)


def parse_json(text: str) -> dict:
    # Drop reasoning blocks some local models emit inline.
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.S)
    if m:
        text = m.group(1)
    else:
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            text = text[start:end + 1]
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"_unparsed": text}
