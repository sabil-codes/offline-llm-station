"""Repo memory: the repo's own conventions file plus lessons Foreman learned on earlier tasks.

- Conventions: AGENTS.md (or CLAUDE.md / CONVENTIONS.md) in the repo, written by you. Put the
  build/test/run commands, the architecture in a paragraph, and the rules ("never edit /vendor").
- Lessons: ~/foreman/memory/<repo>.md, appended after each finished task, newest last, capped.
Both go into the planner, worker and reviewer prompts.
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

from .config import Config
from .llm import LLM

CONVENTION_FILES = ("AGENTS.md", "CLAUDE.md", "CONVENTIONS.md")
MAX_CONVENTIONS = 6000
MAX_LESSONS = 40

LESSON_SYSTEM = """You maintain a short list of lessons for AI agents working on one repository.
From this task's history, write 0 to 3 lessons that would have saved time, each one line, concrete,
about THIS repo (commands, gotchas, conventions, files that matter). No generic advice.
Reply with JSON only: {"lessons": ["..."]}"""


def _lessons_path(cfg: Config, repo: str) -> Path:
    name = re.sub(r"[^A-Za-z0-9_.-]+", "_", os.path.basename(repo.rstrip("/"))) or "repo"
    return cfg.path("memory") / f"{name}.md"


def context(cfg: Config, repo: str, wt: str | None = None) -> str:
    parts = []
    for name in CONVENTION_FILES:
        p = Path(wt or repo) / name
        if p.exists():
            parts.append(f"## Repo conventions ({name})\n{p.read_text()[:MAX_CONVENTIONS]}")
            break
    lp = _lessons_path(cfg, repo)
    if lp.exists():
        lines = [l for l in lp.read_text().splitlines() if l.startswith("- ")][-MAX_LESSONS:]
        if lines:
            parts.append("## Lessons from earlier tasks in this repo\n" + "\n".join(lines))
    return "\n\n".join(parts)


def record(cfg: Config, llm: LLM, task: dict, outcome: str, history: str) -> list[str]:
    """Distill lessons from a finished task and append them. Best effort: never raises."""
    try:
        out = llm.chat_json("reviewer", [
            {"role": "system", "content": LESSON_SYSTEM},
            {"role": "user", "content": f"Task: {task['title']}\nGoal: {task['goal']}\nOutcome: {outcome}"
                                        f"\n\nHistory (newest last):\n{history[-12000:]}"},
        ], max_tokens=1024)
        lessons = [str(l).strip().lstrip("- ") for l in out.get("lessons", []) if str(l).strip()][:3]
        if lessons:
            lp = _lessons_path(cfg, task["repo"])
            stamp = time.strftime("%Y-%m-%d")
            with open(lp, "a") as f:
                for l in lessons:
                    f.write(f"- {l} (task {task['id']}, {stamp})\n")
        return lessons
    except Exception:
        return []
