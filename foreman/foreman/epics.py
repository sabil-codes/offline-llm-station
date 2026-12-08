"""Epics: one big goal -> a graph of small tasks that run unattended on a shared epic branch.

Flow: architect role writes the task graph -> tasks run in dependency order -> each approved task
merges into foreman/epic-<id> automatically -> when all are done the epic waits for you ->
you approve and it merges into your base branch. Your base branch is untouched until then.
"""
from __future__ import annotations

import json
import subprocess

from . import gitops, memory
from .config import Config
from .db import DB
from .llm import LLM
from .notify import notify

ARCHITECT_SYSTEM = """You are the tech lead splitting a large goal into small tasks for autonomous coding
agents running on local models. Each task must:
- deliver one verifiable outcome a mid-level engineer finishes in under an hour,
- name a shell test command that proves it (reuse the repo's test command when that is enough),
- list the keys of the tasks it depends on (earlier tasks only).
Prefer 3 to 12 tasks. Put scaffolding and tests first. Reply with JSON only:
{"tasks": [{"key": "t1", "title": "...", "goal": "...", "test_cmd": "... or null",
            "depends_on": [], "screenshot_cmd": null, "visual_expect": null}],
 "notes": "anything the human should know"}
Use screenshot_cmd/visual_expect only for visible results (UI, game scenes) when the repo has a way
to capture a screenshot to the path in $FOREMAN_SHOT."""


def epic_branch(eid: int) -> str:
    return f"foreman/epic-{eid}"


def plan_epic(cfg: Config, llm: LLM, db: DB, eid: int) -> list[int]:
    e = db.get_epic(eid)
    default_test = e.get("test_cmd")
    repo = e["repo"]
    branch = epic_branch(eid)
    if not gitops.run(["git", "branch", "--list", branch], repo).strip():
        gitops.run(["git", "branch", branch, e["base_branch"]], repo)
    files = gitops.run(["git", "ls-tree", "-r", "--name-only", branch], repo, check=False)
    files = "\n".join(files.splitlines()[:400])
    mem = memory.context(cfg, repo)
    out = llm.chat_json("architect", [
        {"role": "system", "content": ARCHITECT_SYSTEM},
        {"role": "user", "content": f"Goal:\n{e['goal']}\n\nDefault test command: {default_test or 'none'}"
                                    f"\n\n{mem}\n\nRepository files:\n{files}"},
    ], max_tokens=8192)
    specs = out.get("tasks") or []
    if not specs:
        db.update_epic(eid, status="failed", result="architect returned no tasks: "
                       + str(out.get("_unparsed", out))[:2000])
        return []
    ids: dict[str, int] = {}
    for i, t in enumerate(specs):
        key = str(t.get("key") or f"t{i + 1}")
        deps = [ids[d] for d in t.get("depends_on") or [] if d in ids]
        ids[key] = db.add_task(
            title=str(t.get("title") or key)[:120], goal=str(t.get("goal") or ""), repo=repo,
            test_cmd=t.get("test_cmd") or default_test, base_branch=branch, epic_id=eid,
            depends_on=deps, screenshot_cmd=t.get("screenshot_cmd"), visual_expect=t.get("visual_expect"))
    db.update_epic(eid, status="running", branch=branch, result=str(out.get("notes") or ""))
    summary = "\n".join(f"{n}. {t.get('title')}" for n, t in enumerate(specs, 1))
    notify(cfg, f"🗺️ Epic {eid} planned: {e['title']}", f"{len(specs)} tasks:\n{summary}"[:1500])
    return list(ids.values())


def _epic_worktree(cfg: Config, e: dict) -> str:
    wt = cfg.path("root") / f"epic-{e['id']}"
    if not wt.exists():
        gitops.run(["git", "worktree", "add", str(wt), epic_branch(e["id"])], e["repo"])
    return str(wt)


def merge_task(cfg: Config, db: DB, task: dict) -> tuple[bool, str]:
    """Merge an approved task branch into its epic branch. On conflict, abort and report."""
    e = db.get_epic(task["epic_id"])
    wt = _epic_worktree(cfg, e)
    p = subprocess.run(["git", "-c", "user.name=Foreman", "-c", "user.email=foreman@localhost",
                        "merge", "--no-ff", "-m", f"Task {task['id']}: {task['title']}", task["branch"]],
                       cwd=wt, capture_output=True, text=True)
    if p.returncode != 0:
        subprocess.run(["git", "merge", "--abort"], cwd=wt, capture_output=True)
        return False, (p.stdout + p.stderr)[-2000:]
    return True, "merged"


def progress(cfg: Config, db: DB, eid: int) -> str:
    """Recompute an epic's status after one of its tasks changed."""
    e = db.get_epic(eid)
    tasks = db.epic_tasks(eid)
    st = [t["status"] for t in tasks]
    if any(s in ("failed", "cancelled") for s in st):
        if e["status"] != "blocked":
            bad = [t for t in tasks if t["status"] in ("failed", "cancelled")]
            db.update_epic(eid, status="blocked")
            notify(cfg, f"⛔ Epic {eid} blocked: {e['title']}",
                   "Stuck on: " + ", ".join(f"#{t['id']} {t['title']}" for t in bad)
                   + "\nSend the task back with feedback to unblock.", priority="high")
        return "blocked"
    if tasks and all(s == "done" for s in st):
        stat = gitops.run(["git", "diff", "--stat", f"{e['base_branch']}...{epic_branch(eid)}"], e["repo"], check=False)
        db.update_epic(eid, status="needs_review", result=(e["result"] or "") + "\n\n" + stat.strip())
        notify(cfg, f"✅ Epic {eid} ready: {e['title']}",
               f"All {len(tasks)} tasks done on {epic_branch(eid)}.\n{stat.strip()[-600:]}")
        return "needs_review"
    if e["status"] == "blocked":
        db.update_epic(eid, status="running")
    return "running"


def approve(db: DB, eid: int, merge: bool = True) -> str:
    e = db.get_epic(eid)
    if not e:
        return "no such epic"
    if e["status"] != "needs_review":
        return f"epic is {e['status']}, not needs_review"
    msg = f"approved; branch {epic_branch(eid)} kept for you to merge"
    if merge:
        try:
            gitops.merge_into_base(e["repo"], epic_branch(eid), e["base_branch"])
            msg = f"merged {epic_branch(eid)} into {e['base_branch']}"
        except Exception as ex:
            return f"merge refused: {ex}"
    db.update_epic(eid, status="done")
    return msg


def summary(e: dict, tasks: list[dict]) -> str:
    done = sum(t["status"] == "done" for t in tasks)
    return f"epic {e['id']} [{e['status']}] {e['title']}: {done}/{len(tasks)} tasks done"


def to_json(e: dict, tasks: list[dict]) -> str:
    return json.dumps({"epic": e, "tasks": [{k: t[k] for k in ("id", "title", "status", "iteration", "depends_on")}
                                             for t in tasks]}, indent=1, default=str)
