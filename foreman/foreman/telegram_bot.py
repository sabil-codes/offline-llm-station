"""Optional Telegram bot: talk to Foreman from your phone without opening a browser.

Commands (only from TELEGRAM_CHAT_ID):
  /list                      recent tasks
  /show 12                   task detail + last events
  /new <repo> | <title> | <goal> [| <test cmd>]
  /back 12 <feedback>        send back with feedback
  /approve 12 [merge]
  /cancel 12
  /epic <repo> | <title> | <goal> [| <test cmd>]
  /epics                     epic progress
"""
from __future__ import annotations

import logging
import os
import time
from pathlib import Path

import httpx

from . import actions
from .config import Config
from .db import DB

log = logging.getLogger(__name__)


def handle(db: DB, text: str) -> str:
    cmd, _, rest = text.strip().partition(" ")
    cmd = cmd.split("@")[0].lower()
    try:
        if cmd == "/list":
            return "\n".join(actions.summary(t) for t in db.list(limit=15)) or "no tasks"
        if cmd == "/show":
            t = db.get(int(rest))
            if not t:
                return "no such task"
            ev = db.events(t["id"], limit=100000)[-5:]
            lines = [actions.summary(t), t["result"] or ""]
            lines += [f"[{e['kind']}] {e['message'][:400]}" for e in ev]
            return "\n\n".join(lines)
        if cmd == "/new":
            parts = [p.strip() for p in rest.split("|")]
            if len(parts) < 3:
                return "usage: /new <repo> | <title> | <goal> [| <test cmd>]"
            repo = str(Path(parts[0]).expanduser())
            if not Path(repo, ".git").exists():
                return f"{repo} is not a git repo"
            tid = db.add_task(parts[1], parts[2], repo, parts[3] if len(parts) > 3 else None)
            return f"queued task {tid}"
        if cmd == "/back":
            tid, _, fb = rest.partition(" ")
            return actions.revise(db, int(tid), fb)
        if cmd == "/approve":
            tid, _, m = rest.partition(" ")
            return actions.approve(db, int(tid), merge=m.strip() == "merge")
        if cmd == "/epic":
            parts = [p.strip() for p in rest.split("|")]
            if len(parts) < 3:
                return "usage: /epic <repo> | <title> | <goal> [| <test cmd>]"
            repo = str(Path(parts[0]).expanduser())
            if not Path(repo, ".git").exists():
                return f"{repo} is not a git repo"
            return f"epic {db.add_epic(parts[1], parts[2], repo, 'main', parts[3] if len(parts) > 3 else None)} queued"
        if cmd == "/epics":
            from . import epics
            return "\n".join(epics.summary(e, db.epic_tasks(e["id"])) for e in db.list_epics()) or "no epics"
        if cmd == "/cancel":
            return actions.cancel(db, int(rest))
    except (ValueError, KeyError) as e:
        return f"error: {e}"
    return __doc__.split("Commands", 1)[1]


def run(cfg: Config, db: DB) -> None:
    n = cfg.notify
    token = os.environ[n.get("telegram_token_env", "TELEGRAM_BOT_TOKEN")]
    chat_id = str(os.environ[n.get("telegram_chat_id_env", "TELEGRAM_CHAT_ID")])
    base = f"https://api.telegram.org/bot{token}"
    offset = 0
    with httpx.Client(timeout=70) as c:
        while True:
            try:
                r = c.get(f"{base}/getUpdates", params={"timeout": 60, "offset": offset})
                for u in r.json().get("result", []):
                    offset = u["update_id"] + 1
                    msg = u.get("message") or {}
                    if str(msg.get("chat", {}).get("id")) != chat_id or "text" not in msg:
                        continue  # ignore strangers
                    c.post(f"{base}/sendMessage", json={"chat_id": chat_id, "text": handle(db, msg["text"])[:4000]})
            except Exception as e:
                log.warning("telegram poll error: %s", e)
                time.sleep(5)
