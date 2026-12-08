"""End-to-end loop test with a scripted fake model (no GPU, no network)."""
import json
import subprocess
import textwrap

import yaml

from foreman import actions
from foreman import config as config_mod
from foreman.db import DB
from foreman.loop import daemon


class FakeLLM:
    """Planner returns a plan; worker first sends a wrong fix, then the right one; reviewer approves."""

    def __init__(self):
        self.worker_calls = 0

    def chat(self, role, messages, **kw):
        if role == "planner":
            return "```json\n" + json.dumps({"steps": ["fix add()"], "acceptance": ["tests pass"]}) + "\n```"
        if role == "worker":
            self.worker_calls += 1
            ctx = messages[-1]["content"]
            old = "a - b" if "return a - b" in ctx else "a * b"
            new = "a - b" if self.worker_calls == 1 else "a + b"
            return textwrap.dedent(f"""\
                ```diff
                --- a/calc.py
                +++ b/calc.py
                @@ -1,2 +1,2 @@
                 def add(a, b):
                -    return {old}
                +    return {new}
                ```
                Fixed add.""")
        if role == "reviewer":
            return '<think>looks fine</think>{"verdict": "approve", "feedback": "", "summary": "add() fixed"}'
        raise AssertionError(role)

    def chat_json(self, role, messages, **kw):
        from foreman.llm import parse_json
        return parse_json(self.chat(role, messages, **kw))


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def test_loop_end_to_end(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "calc.py").write_text("def add(a, b):\n    return a * b\n")
    (repo / "test_calc.py").write_text("from calc import add\nassert add(2, 3) == 5\n")
    git(repo, "init", "-q", "-b", "main")
    git(repo, "add", ".")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")

    raw = yaml.safe_load(open(config_mod.DEFAULT_CONFIG))
    raw["harness"] = "builtin"
    raw["workspace"] = {"root": str(tmp_path / "work"), "db": str(tmp_path / "f.db"), "logs": str(tmp_path / "logs")}
    cfg_file = tmp_path / "foreman.yaml"
    cfg_file.write_text(yaml.safe_dump(raw))
    monkeypatch.delenv("NTFY_TOPIC", raising=False)
    monkeypatch.delenv("FOREMAN_HARNESS", raising=False)

    cfg = config_mod.load(cfg_file)
    db = DB(cfg.path("db"))
    tid = db.add_task("fix add", "add() should add", str(repo), test_cmd="python -B test_calc.py")

    fake = FakeLLM()
    monkeypatch.setattr("foreman.loop.LLM", lambda cfg: fake)
    daemon(cfg, db, once=True)

    t = db.get(tid)
    kinds = [e["kind"] for e in db.events(tid)]
    assert t["status"] == "needs_review", (t, db.events(tid))
    assert t["iteration"] == 2            # first attempt failed tests, second passed
    assert "test" in kinds and "review" in kinds and "plan" in kinds
    assert "add() fixed" in t["result"]

    # human approves and merges into main
    assert actions.approve(db, tid, merge=True).startswith("merged")
    assert "a + b" in (repo / "calc.py").read_text()
    assert db.get(tid)["status"] == "done"


def test_revise_requeues(tmp_path):
    db = DB(tmp_path / "f.db")
    tid = db.add_task("t", "g", "/tmp")
    db.update(tid, status="failed", iteration=6)
    assert actions.revise(db, tid, "try X") == "requeued with your feedback"
    t = db.get(tid)
    assert t["status"] == "queued" and t["max_iters"] == 9
