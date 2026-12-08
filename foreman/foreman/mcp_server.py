"""MCP server so Claude (Claude Code, Claude Desktop) can drive your local fleet.

Claude becomes the manager: it can queue work for local models, read their progress,
review the result and approve or send it back. Register with:
  claude mcp add foreman -- foreman mcp
"""
from __future__ import annotations

import json
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from . import actions
from . import config as config_mod
from .db import DB


def build() -> MCPServer:
    cfg = config_mod.load()
    db = DB(cfg.path("db"))
    mcp = MCPServer("foreman")

    @mcp.tool()
    def submit_task(title: str, goal: str, repo: str, test_cmd: str | None = None,
                    base_branch: str = "main", priority: int = 0) -> str:
        """Queue a coding task for the local models. repo is a git repo path on the Mac.
        goal should state the outcome and constraints; test_cmd must exit 0 when done."""
        repo_path = Path(repo).expanduser()
        if not (repo_path / ".git").exists():
            return f"{repo} is not a git repository"
        tid = db.add_task(title, goal, str(repo_path), test_cmd, base_branch, priority)
        return f"queued task {tid}"

    @mcp.tool()
    def list_tasks(status: str | None = None, limit: int = 20) -> str:
        """List recent tasks, optionally filtered by status
        (queued, running, needs_review, done, failed, cancelled)."""
        return "\n".join(actions.summary(t) for t in db.list(status, limit)) or "no tasks"

    @mcp.tool()
    def task_detail(task_id: int, last_events: int = 15) -> str:
        """Show a task's plan, result and its latest events (work output, tests, reviews)."""
        t = db.get(task_id)
        if not t:
            return "no such task"
        ev = db.events(task_id, limit=100000)[-last_events:]
        return json.dumps({"task": t, "events": ev}, indent=1, default=str)[:60000]

    @mcp.tool()
    def task_diff(task_id: int) -> str:
        """The full diff of a task's branch against its base branch."""
        from . import gitops
        t = db.get(task_id)
        if not t or not t["worktree"]:
            return "no worktree yet"
        return gitops.diff_vs_base(t["worktree"], t["base_branch"], max_chars=100000) or "(empty diff)"

    @mcp.tool()
    def send_back(task_id: int, feedback: str) -> str:
        """Requeue a finished or failed task with review feedback for the local worker."""
        return actions.revise(db, task_id, feedback)

    @mcp.tool()
    def approve_task(task_id: int, merge: bool = False) -> str:
        """Approve a task in needs_review. merge=True merges its branch into the base branch."""
        return actions.approve(db, task_id, merge)

    @mcp.tool()
    def cancel_task(task_id: int) -> str:
        """Cancel a queued or running task."""
        return actions.cancel(db, task_id)

    return mcp


def main() -> None:
    build().run()
