"""Push notifications to your phone: ntfy (simplest) and/or Telegram."""
from __future__ import annotations

import logging
import os

import httpx

from .config import Config

log = logging.getLogger(__name__)


def notify(cfg: Config, title: str, message: str, priority: str = "default",
           click_url: str | None = None) -> None:
    n = cfg.notify
    topic = os.environ.get(n.get("ntfy_topic_env", "NTFY_TOPIC"))
    if topic:
        headers = {"Title": title.encode("utf-8", "ignore").decode("latin-1", "ignore"),
                   "Priority": priority, "Tags": "robot"}
        if click_url:
            headers["Click"] = click_url
        try:
            httpx.post(f"{n.get('ntfy_url', 'https://ntfy.sh').rstrip('/')}/{topic}",
                       content=message.encode(), headers=headers, timeout=10)
        except httpx.HTTPError as e:
            log.warning("ntfy failed: %s", e)

    token = os.environ.get(n.get("telegram_token_env", "TELEGRAM_BOT_TOKEN"))
    chat = os.environ.get(n.get("telegram_chat_id_env", "TELEGRAM_CHAT_ID"))
    if token and chat:
        try:
            httpx.post(f"https://api.telegram.org/bot{token}/sendMessage",
                       json={"chat_id": chat, "text": f"*{title}*\n{message}"[:4000],
                             "parse_mode": "Markdown"}, timeout=10)
        except httpx.HTTPError as e:
            log.warning("telegram failed: %s", e)
