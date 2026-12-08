"""The agent loop: plan -> (work -> test -> review)* -> needs_review.

Planner and reviewer are model *roles* (local or Claude, set in foreman.yaml).
The worker is a coding harness acting in the task's own git worktree.
"""
from __future__ import annotations

import json
import logging
import time

from . import gitops, workers
from .config import Config
from .db import DB
from .llm import LLM
from .notify import notify

log = logging.getLogger(__name__)

PLANNER_SYSTEM = """You are the planner for an autonomous coding agent. Break the goal into a short,
ordered list of concrete steps a mid-level engineer could do in one sitting each, and state how
we will know the work is done. Reply with JSON only:
{"steps": ["..."], "acceptance": ["..."], "suggested_test_cmd": "... or null", "risks": ["..."]}"""

REVIEWER_SYSTEM = """You are a strict code reviewer. Judge whether the diff achieves the goal and the
acceptance criteria without breaking anything, adding junk files, or leaving TODO stubs.
Reply with JSON only:
{"verdict": "approve" | "revise", "feedback": "specific, actionable instructions for the next attempt",
 "summary": "one paragraph for the human"}"""


class Cancelled(Exception):
    pass


def _check(db: DB, tid: int) -> None:
    if db.status(tid) == "cancelled":
        raise Cancelled()


def _latest_human_feedback(db: DB, tid: int) -> str:
    human = [e for e in db.events(tid, limit=10000) if e["kind"] == "human"]
    return human[-1]["message"] if human else ""


def plan_task(cfg: Config, llm: LLM, db: DB, task: dict, wt: str) -> dict:
    if task.get("plan"):
        return json.loads(task["plan"])
    files = gitops.file_list(wt)
    plan = llm.chat_json("planner", [
        {"role": "system", "content": PLANNER_SYSTEM},
        {"role": "user", "content": f"Goal:\n{task['goal']}\n\nTest command: {task['test_cmd'] or 'none given'}"
                                    f"\n\nRepository files:\n{files}"},
    ])
    db.update(task["id"], plan=json.dumps(plan))
    steps = plan.get("steps") or [plan.get("_unparsed", "")[:500]]
    db.log(task["id"], "plan", "\n".join(f"{i + 1}. {s}" for i, s in enumerate(steps)))
    return plan


def worker_prompt(task: dict, plan: dict, feedback: str, iteration: int) -> str:
    steps = "\n".join(f"{i + 1}. {s}" for i, s in enumerate(plan.get("steps", [])))
    acc = "\n".join(f"- {a}" for a in plan.get("acceptance", []))
    parts = [f"# Task: {task['title']}", f"## Goal\n{task['goal']}",
             f"## Plan\n{steps or '(no plan)'}", f"## Done when\n{acc or '- the goal is met'}"]
    if task.get("test_cmd"):
        parts.append(f"## Tests\nThis must pass: `{task['test_cmd']}`. Run it yourself before finishing.")
    if feedback:
        parts.append(f"## Feedback from attempt {iteration - 1} (fix this first)\n{feedback}")
    parts.append("## Rules\n- Work only inside this repository.\n- Do not commit; Foreman commits for you."
                 "\n- Do not delete tests to make them pass.\n- Keep changes focused on the goal.")
    return "\n\n".join(parts)


def review(llm: LLM, task: dict, plan: dict, diff: str, test_out: str) -> dict:
    verdict = llm.chat_json("reviewer", [
        {"role": "system", "content": REVIEWER_SYSTEM},
        {"role": "user", "content": f"Goal:\n{task['goal']}\n\nAcceptance:\n"
                                    f"{json.dumps(plan.get('acceptance', []))}\n\nTest output:\n{test_out[-3000:]}"
                                    f"\n\nDiff:\n{diff}"},
    ])
    if verdict.get("verdict") not in ("approve", "revise"):
        verdict = {"verdict": "revise", "feedback": verdict.get("_unparsed", "reviewer reply unreadable")[:2000]}
    return verdict


def run_task(cfg: Config, db: DB, task: dict, llm: LLM | None = None) -> str:
    llm = llm or LLM(cfg)
    tid = task["id"]
    loop = cfg.loop
    max_iters = task["max_iters"] or loop["max_iterations"]
    try:
        branch, wt = gitops.ensure_worktree(task["repo"], cfg.path("root"), tid, task["title"], task["base_branch"])
        db.update(tid, branch=branch, worktree=wt)
        db.log(tid, "info", f"worktree {wt} on branch {branch}")

        plan = plan_task(cfg, llm, db, task, wt)
        _check(db, tid)
        feedback = _latest_human_feedback(db, tid)
        iteration = task["iteration"]

        while iteration < max_iters:
            iteration += 1
            db.update(tid, iteration=iteration)
            started = time.time()
            out = workers.run_harness(cfg, llm, wt, worker_prompt(task, plan, feedback, iteration),
                                      loop["step_timeout_s"])
            db.log(tid, "work", f"iteration {iteration} ({time.time() - started:.0f}s)\n{out[-4000:]}")
            _check(db, tid)

            changed = gitops.commit_all(wt, f"foreman: task {tid} iteration {iteration}")
            if not changed and not gitops.diffstat(wt, task["base_branch"]):
                feedback = "You made no changes. Edit the files needed to complete the goal."
                db.log(tid, "review", feedback)
                continue

            ok, test_out = workers.run_tests(wt, task["test_cmd"], loop["test_timeout_s"])
            db.log(tid, "test", ("PASS\n" if ok else "FAIL\n") + test_out[-4000:])
            _check(db, tid)
            if not ok:
                feedback = f"The tests failed. Fix the cause, not the tests.\n{test_out[-4000:]}"
                continue

            verdict = review(llm, task, plan, gitops.diff_vs_base(wt, task["base_branch"]), test_out)
            db.log(tid, "review", f"{verdict['verdict']}: {verdict.get('feedback', '')}")
            if verdict["verdict"] == "approve":
                summary = verdict.get("summary") or verdict.get("feedback", "")
                stat = gitops.diffstat(wt, task["base_branch"])
                db.update(tid, status="needs_review", result=f"{summary}\n\n{stat}")
                notify(cfg, f"✅ Task {tid} ready: {task['title']}",
                       f"{summary[:600]}\n\nBranch {branch}, {iteration} iteration(s).")
                return "needs_review"
            feedback = verdict.get("feedback", "")

        db.update(tid, status="failed", result=f"Gave up after {iteration} iterations. Last feedback:\n{feedback}")
        db.log(tid, "error", "iteration budget exhausted")
        notify(cfg, f"❌ Task {tid} stuck: {task['title']}", feedback[:800], priority="high")
        return "failed"
    except Cancelled:
        db.log(tid, "info", "cancelled by user")
        return "cancelled"
    except Exception as e:  # keep the daemon alive no matter what one task does
        log.exception("task %s crashed", tid)
        db.update(tid, status="failed", result=f"crash: {e}")
        db.log(tid, "error", f"crash: {e}")
        notify(cfg, f"💥 Task {tid} crashed: {task['title']}", str(e)[:800], priority="high")
        return "failed"


def daemon(cfg: Config, db: DB, once: bool = False) -> None:
    n = db.requeue_stale()
    if n:
        log.info("requeued %d task(s) left running by a previous crash", n)
    llm = LLM(cfg)
    while True:
        task = db.claim_next()
        if task:
            log.info("running task %s: %s", task["id"], task["title"])
            run_task(cfg, db, task, llm)
        elif once:
            return
        else:
            time.sleep(cfg.loop["poll_interval_s"])
