"""Human actions shared by the web API, the MCP server, Telegram and the CLI."""
from __future__ import annotations

from . import gitops
from .db import DB, TERMINAL


def cancel(db: DB, tid: int) -> str:
    t = db.get(tid)
    if not t:
        return "no such task"
    if t["status"] in TERMINAL:
        return f"task already {t['status']}"
    db.update(tid, status="cancelled")
    db.log(tid, "human", "cancel")
    return "cancelled"


def revise(db: DB, tid: int, feedback: str, extra_iters: int = 3) -> str:
    """Send a finished/failed task back to the loop with your instructions."""
    t = db.get(tid)
    if not t:
        return "no such task"
    if t["status"] == "running":
        return "task is running; cancel it first or wait"
    db.log(tid, "human", feedback)
    db.update(tid, status="queued", max_iters=t["iteration"] + extra_iters)
    return "requeued with your feedback"


def approve(db: DB, tid: int, merge: bool = False) -> str:
    t = db.get(tid)
    if not t:
        return "no such task"
    if t["status"] != "needs_review":
        return f"task is {t['status']}, not needs_review"
    msg = f"approved; branch {t['branch']} kept for you to merge"
    if merge:
        try:
            gitops.merge_into_base(t["repo"], t["branch"], t["base_branch"])
            msg = f"merged {t['branch']} into {t['base_branch']}"
        except Exception as e:
            return f"merge refused: {e}"
    db.update(tid, status="done")
    db.log(tid, "human", msg)
    return msg


def summary(t: dict) -> str:
    return f"#{t['id']} [{t['status']}] {t['title']} (iter {t['iteration']}) {t['branch'] or ''}".strip()
