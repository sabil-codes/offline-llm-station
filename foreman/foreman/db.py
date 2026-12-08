"""SQLite task queue. One file, survives restarts, safe for a daemon + API + MCP at once."""
from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  title       TEXT NOT NULL,
  goal        TEXT NOT NULL,
  repo        TEXT NOT NULL,          -- absolute path to a git repo on the Mac
  base_branch TEXT NOT NULL DEFAULT 'main',
  test_cmd    TEXT,                   -- shell command that must exit 0, e.g. "npm test"
  status      TEXT NOT NULL DEFAULT 'queued',
      -- queued | running | needs_review | done | failed | cancelled
  priority    INTEGER NOT NULL DEFAULT 0,
  max_iters   INTEGER,
  iteration   INTEGER NOT NULL DEFAULT 0,
  branch      TEXT,
  worktree    TEXT,
  plan        TEXT,
  result      TEXT,
  created_at  REAL NOT NULL,
  updated_at  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id  INTEGER NOT NULL REFERENCES tasks(id),
  ts       REAL NOT NULL,
  kind     TEXT NOT NULL,             -- plan | work | test | review | info | error | human
  message  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status, priority DESC, id);
CREATE INDEX IF NOT EXISTS idx_events_task ON events(task_id, id);
"""

TERMINAL = {"done", "failed", "cancelled"}


class DB:
    def __init__(self, path: str | Path):
        self.path = str(path)
        with self.conn() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def conn(self):
        c = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        try:
            yield c
        finally:
            c.close()

    # ---- tasks ----
    def add_task(self, title: str, goal: str, repo: str, test_cmd: str | None = None,
                 base_branch: str = "main", priority: int = 0, max_iters: int | None = None) -> int:
        now = time.time()
        with self.conn() as c:
            cur = c.execute(
                "INSERT INTO tasks(title,goal,repo,base_branch,test_cmd,priority,max_iters,created_at,updated_at)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (title, goal, repo, base_branch, test_cmd, priority, max_iters, now, now))
            tid = cur.lastrowid
        self.log(tid, "info", f"queued: {title}")
        return tid

    def get(self, tid: int) -> dict | None:
        with self.conn() as c:
            row = c.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
        return dict(row) if row else None

    def list(self, status: str | None = None, limit: int = 50) -> list[dict]:
        q, args = "SELECT * FROM tasks", []
        if status:
            q += " WHERE status=?"
            args.append(status)
        q += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        with self.conn() as c:
            return [dict(r) for r in c.execute(q, args).fetchall()]

    def claim_next(self) -> dict | None:
        """Atomically move the highest-priority queued task to running."""
        with self.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT * FROM tasks WHERE status='queued' "
                            "ORDER BY priority DESC, id LIMIT 1").fetchone()
            if not row:
                c.execute("COMMIT")
                return None
            c.execute("UPDATE tasks SET status='running', updated_at=? WHERE id=?", (time.time(), row["id"]))
            c.execute("COMMIT")
        return self.get(row["id"])

    def update(self, tid: int, **fields) -> None:
        if not fields:
            return
        fields["updated_at"] = time.time()
        cols = ", ".join(f"{k}=?" for k in fields)
        vals = [json.dumps(v) if isinstance(v, (dict, list)) else v for v in fields.values()]
        with self.conn() as c:
            c.execute(f"UPDATE tasks SET {cols} WHERE id=?", (*vals, tid))

    def status(self, tid: int) -> str | None:
        t = self.get(tid)
        return t["status"] if t else None

    def requeue_stale(self) -> int:
        """On daemon start, tasks left 'running' by a crash go back to the queue."""
        with self.conn() as c:
            n = c.execute("UPDATE tasks SET status='queued' WHERE status='running'").rowcount
        return n

    # ---- events ----
    def log(self, tid: int, kind: str, message: str) -> None:
        with self.conn() as c:
            c.execute("INSERT INTO events(task_id,ts,kind,message) VALUES(?,?,?,?)",
                      (tid, time.time(), kind, message[:20000]))

    def events(self, tid: int, after_id: int = 0, limit: int = 200) -> list[dict]:
        with self.conn() as c:
            return [dict(r) for r in c.execute(
                "SELECT * FROM events WHERE task_id=? AND id>? ORDER BY id LIMIT ?",
                (tid, after_id, limit)).fetchall()]
