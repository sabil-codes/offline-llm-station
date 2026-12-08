"""Epics (task graph on an epic branch), escalation ladder, visual checks, repo memory."""
import json
import subprocess
import textwrap

import yaml

from foreman import config as config_mod
from foreman import epics
from foreman.db import DB
from foreman.llm import parse_json
from foreman.loop import daemon


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def make_repo(tmp_path):
    repo = tmp_path / "game"
    repo.mkdir()
    (repo / "AGENTS.md").write_text("Run tests with: python -B -m pytest -q\nNever touch vendor/.\n")
    (repo / "README.md").write_text("tiny game\n")
    git(repo, "init", "-q", "-b", "main")
    git(repo, "add", ".")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
    return repo


def make_cfg(tmp_path, monkeypatch, **overrides):
    raw = yaml.safe_load(open(config_mod.DEFAULT_CONFIG))
    raw["harness"] = "builtin"
    raw["workspace"] = {"root": str(tmp_path / "work"), "db": str(tmp_path / "f.db"),
                        "logs": str(tmp_path / "logs"), "memory": str(tmp_path / "mem")}
    raw.update(overrides)
    f = tmp_path / "foreman.yaml"
    f.write_text(yaml.safe_dump(raw))
    monkeypatch.delenv("NTFY_TOPIC", raising=False)
    monkeypatch.delenv("FOREMAN_HARNESS", raising=False)
    return config_mod.load(f)


def new_file_diff(path, body):
    lines = body.splitlines()
    hunk = "\n".join("+" + l for l in lines)
    return f"```diff\n--- /dev/null\n+++ b/{path}\n@@ -0,0 +1,{len(lines)} @@\n{hunk}\n```\ndone"


class FakeLLM:
    def __init__(self):
        self.calls = []          # (role, model)
        self.prompts = []

    def chat(self, role, messages, model=None, **kw):
        self.calls.append((role, model))
        last = messages[-1]["content"]
        text = last if isinstance(last, str) else last[0]["text"]
        self.prompts.append((role, text))
        if role == "architect":
            return json.dumps({"tasks": [
                {"key": "a", "title": "Add score module", "goal": "score.py with add_points", "depends_on": []},
                {"key": "b", "title": "Add level module", "goal": "level.py using score", "depends_on": ["a"]},
            ], "notes": "two steps"})
        if role == "planner":
            return '{"steps": ["do it"], "acceptance": ["tests pass"]}'
        if role == "worker":
            if "Add score module" in text:
                return new_file_diff("score.py", "def add_points(s, n):\n    return s + n")
            if "Add level module" in text:
                return new_file_diff("level.py", "from score import add_points\nLEVEL_BONUS = add_points(0, 10)")
            if "Fix add" in text:
                n = sum(1 for r, _ in self.calls if r == "worker")
                if n == 1:
                    return new_file_diff("fix.py", "VALUE = 1")
                if n == 2:
                    return "I could not figure it out."
                return "```diff\n--- a/fix.py\n+++ b/fix.py\n@@ -1 +1 @@\n-VALUE = 1\n+VALUE = 2\n```"
            if "Draw title" in text:
                return new_file_diff("title.txt", "TITLE")
        if role == "vision":
            return '{"verdict": "pass", "feedback": ""}'
        if role == "reviewer":
            if "lessons" in messages[0]["content"]:
                return '{"lessons": ["level.py imports score.py; build score first"]}'
            return '{"verdict": "approve", "feedback": "", "summary": "ok"}'
        raise AssertionError(role)

    def chat_json(self, role, messages, **kw):
        return parse_json(self.chat(role, messages, **kw))


def test_epic_runs_task_graph_and_merges(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    cfg = make_cfg(tmp_path, monkeypatch)
    db = DB(cfg.path("db"))
    fake = FakeLLM()
    monkeypatch.setattr("foreman.loop.LLM", lambda cfg: fake)

    eid = db.add_epic("Scoring", "Add scoring and levels", str(repo), test_cmd="python -B -c 'import score'")
    daemon(cfg, db, once=True)

    tasks = db.epic_tasks(eid)
    assert [t["status"] for t in tasks] == ["done", "done"], [db.events(t["id"]) for t in tasks]
    assert json.loads(tasks[1]["depends_on"]) == [tasks[0]["id"]]
    assert db.get_epic(eid)["status"] == "needs_review"
    # main untouched until approval
    assert not (repo / "score.py").exists()
    assert epics.approve(db, eid).startswith("merged")
    assert (repo / "score.py").exists() and (repo / "level.py").exists()
    # task 2 was built on top of task 1 (its worktree started from the epic branch)
    assert "Add score module" in [p for r, p in fake.prompts if r == "worker"][0]
    # repo memory: AGENTS.md reached the worker; a lesson was recorded
    assert any("Never touch vendor" in p for r, p in fake.prompts if r == "worker")
    assert "build score first" in (tmp_path / "mem" / "game.md").read_text()


def test_escalation_ladder(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    cfg = make_cfg(tmp_path, monkeypatch, escalation={
        "iters_per_rung": 2, "allow_cloud": False,
        "rungs": [{"model": "fast"}, {"model": "strong"}, {"model": "cloud", "cloud": True}]})
    assert cfg.worker_rungs() == ["fast", "strong"]
    assert [cfg.worker_for_iteration(i) for i in range(1, 6)] == ["fast", "fast", "strong", "strong", "strong"]

    db = DB(cfg.path("db"))
    fake = FakeLLM()
    monkeypatch.setattr("foreman.loop.LLM", lambda cfg: fake)
    tid = db.add_task("Fix add", "make VALUE 2", str(repo),
                      test_cmd="python -B -c 'import fix; assert fix.VALUE == 2'")
    daemon(cfg, db, once=True)
    assert db.get(tid)["status"] == "needs_review", db.events(tid)
    workers_used = [m for r, m in fake.calls if r == "worker"]
    assert workers_used[:3] == ["fast", "fast", "strong"]
    assert any("escalating worker fast -> strong" in e["message"] for e in db.events(tid))


def test_visual_check(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    cfg = make_cfg(tmp_path, monkeypatch)
    db = DB(cfg.path("db"))
    fake = FakeLLM()
    monkeypatch.setattr("foreman.loop.LLM", lambda cfg: fake)
    shot = textwrap.dedent("""python -B -c "import os,base64;open(os.environ['FOREMAN_SHOT'],'wb').write(base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=='))" """).strip()
    tid = db.add_task("Draw title", "show the title", str(repo), screenshot_cmd=shot,
                      visual_expect="The word TITLE centred")
    daemon(cfg, db, once=True)
    assert db.get(tid)["status"] == "needs_review", db.events(tid)
    assert any(e["kind"] == "look" and e["message"].startswith("PASS") for e in db.events(tid))
    assert ("vision", None) in fake.calls


def test_migration_adds_columns(tmp_path):
    import sqlite3
    p = tmp_path / "old.db"
    c = sqlite3.connect(p)
    c.executescript("CREATE TABLE tasks (id INTEGER PRIMARY KEY, title TEXT, goal TEXT, repo TEXT, "
                    "base_branch TEXT, test_cmd TEXT, status TEXT DEFAULT 'queued', priority INTEGER DEFAULT 0, "
                    "max_iters INTEGER, iteration INTEGER DEFAULT 0, branch TEXT, worktree TEXT, plan TEXT, "
                    "result TEXT, created_at REAL, updated_at REAL);")
    c.close()
    db = DB(p)
    tid = db.add_task("t", "g", "/tmp", epic_id=None, depends_on=[1])
    assert json.loads(db.get(tid)["depends_on"]) == [1]
