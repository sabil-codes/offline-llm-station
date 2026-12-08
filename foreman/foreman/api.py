"""HTTP API + a single-page phone UI. Serve it on your tailnet; protect it with FOREMAN_TOKEN."""
from __future__ import annotations

import hmac
import os
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from . import actions
from .config import Config
from .db import DB

UI = Path(__file__).with_name("ui.html")


class NewTask(BaseModel):
    title: str
    goal: str
    repo: str
    test_cmd: str | None = None
    base_branch: str = "main"
    priority: int = 0
    max_iters: int | None = None


class NewEpic(BaseModel):
    title: str
    goal: str
    repo: str
    test_cmd: str | None = None
    base_branch: str = "main"


class Feedback(BaseModel):
    feedback: str


def create_app(cfg: Config, db: DB) -> FastAPI:
    app = FastAPI(title="Foreman")
    token = os.environ.get(cfg.api.get("token_env", "FOREMAN_TOKEN"), "")

    def auth(authorization: str = Header(default=""), t: str = Query(default="")):
        given = authorization.removeprefix("Bearer ").strip() or t
        if token and not hmac.compare_digest(given, token):
            raise HTTPException(401, "bad token")

    @app.get("/", response_class=HTMLResponse)
    def ui():
        return UI.read_text()

    @app.get("/api/tasks", dependencies=[Depends(auth)])
    def list_tasks(status: str | None = None, limit: int = 50):
        return db.list(status, limit)

    @app.post("/api/tasks", dependencies=[Depends(auth)])
    def add_task(t: NewTask):
        if not Path(t.repo).expanduser().joinpath(".git").exists():
            raise HTTPException(400, f"{t.repo} is not a git repo on this Mac")
        tid = db.add_task(t.title, t.goal, str(Path(t.repo).expanduser()), t.test_cmd,
                          t.base_branch, t.priority, t.max_iters)
        return db.get(tid)

    @app.get("/api/tasks/{tid}", dependencies=[Depends(auth)])
    def get_task(tid: int, after: int = 0):
        t = db.get(tid)
        if not t:
            raise HTTPException(404)
        return {"task": t, "events": db.events(tid, after)}

    @app.post("/api/tasks/{tid}/cancel", dependencies=[Depends(auth)])
    def cancel(tid: int):
        return {"result": actions.cancel(db, tid)}

    @app.post("/api/tasks/{tid}/revise", dependencies=[Depends(auth)])
    def revise(tid: int, f: Feedback):
        return {"result": actions.revise(db, tid, f.feedback)}

    @app.post("/api/tasks/{tid}/approve", dependencies=[Depends(auth)])
    def approve(tid: int, merge: bool = False):
        return {"result": actions.approve(db, tid, merge)}

    @app.get("/api/epics", dependencies=[Depends(auth)])
    def list_epics():
        return [{**e, "tasks": db.epic_tasks(e["id"])} for e in db.list_epics()]

    @app.post("/api/epics", dependencies=[Depends(auth)])
    def add_epic(e: NewEpic):
        repo = Path(e.repo).expanduser()
        if not (repo / ".git").exists():
            raise HTTPException(400, f"{e.repo} is not a git repo on this Mac")
        return db.get_epic(db.add_epic(e.title, e.goal, str(repo), e.base_branch, e.test_cmd))

    @app.post("/api/epics/{eid}/approve", dependencies=[Depends(auth)])
    def approve_epic(eid: int, merge: bool = True):
        from . import epics
        return {"result": epics.approve(db, eid, merge)}

    @app.get("/healthz")
    def health():
        return {"ok": True}

    return app
