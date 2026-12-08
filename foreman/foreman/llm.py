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
             max_tokens: int = 8192, model: str | None = None) -> str:
        model = model or self.cfg.role_model(role)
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


def image_message(text: str, png_paths: list[str]) -> dict:
    """An OpenAI-style user message carrying screenshots as data URLs (works for local VLMs and Claude)."""
    import base64
    parts: list[dict] = [{"type": "text", "text": text}]
    for p in png_paths:
        b64 = base64.b64encode(open(p, "rb").read()).decode()
        parts.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}})
    return {"role": "user", "content": parts}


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
