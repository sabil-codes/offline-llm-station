"""The agent loop: plan -> (work -> test -> [look] -> review)* -> done / needs_review.

Planner, reviewer, vision and architect are model *roles* (local or Claude, set in foreman.yaml).
The worker is a coding harness acting in the task's own git worktree; its model climbs the
escalation ladder when attempts keep failing. Repo conventions and lessons from earlier tasks
are fed into every prompt, and new lessons are recorded when a task ends.
"""
from __future__ import annotations

import json
import logging
import time

from . import epics, gitops, memory, workers
from .config import Config
from .db import DB
from .llm import LLM, image_message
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

VISION_SYSTEM = """You check screenshots of a program under development (often a game or UI).
Compare what you see with the expectation. Be literal: missing, overlapping or garbled elements fail.
Reply with JSON only: {"verdict": "pass" | "fail", "feedback": "what is wrong and where, if it fails"}"""


class Cancelled(Exception):
    pass


def _check(db: DB, tid: int) -> None:
    if db.status(tid) == "cancelled":
        raise Cancelled()


def _latest_human_feedback(db: DB, tid: int) -> str:
    human = [e for e in db.events(tid, limit=10000) if e["kind"] == "human"]
    return human[-1]["message"] if human else ""


def _history(db: DB, tid: int) -> str:
    return "\n\n".join(f"[{e['kind']}] {e['message'][:1500]}" for e in db.events(tid, limit=10000))


def plan_task(cfg: Config, llm: LLM, db: DB, task: dict, wt: str, mem: str) -> dict:
    if task.get("plan"):
        return json.loads(task["plan"])
    plan = llm.chat_json("planner", [
        {"role": "system", "content": PLANNER_SYSTEM},
        {"role": "user", "content": f"Goal:\n{task['goal']}\n\nTest command: {task['test_cmd'] or 'none given'}"
                                    f"\n\n{mem}\n\nRepository files:\n{gitops.file_list(wt)}"},
    ])
    db.update(task["id"], plan=json.dumps(plan))
    steps = plan.get("steps") or [plan.get("_unparsed", "")[:500]]
    db.log(task["id"], "plan", "\n".join(f"{i + 1}. {s}" for i, s in enumerate(steps)))
    return plan


def worker_prompt(task: dict, plan: dict, feedback: str, iteration: int, mem: str = "") -> str:
    steps = "\n".join(f"{i + 1}. {s}" for i, s in enumerate(plan.get("steps", [])))
    acc = "\n".join(f"- {a}" for a in plan.get("acceptance", []))
    parts = [f"# Task: {task['title']}", f"## Goal\n{task['goal']}",
             f"## Plan\n{steps or '(no plan)'}", f"## Done when\n{acc or '- the goal is met'}"]
    if task.get("visual_expect"):
        parts.append(f"## It must look like this\n{task['visual_expect']}")
    if mem:
        parts.append(mem)
    if task.get("test_cmd"):
        parts.append(f"## Tests\nThis must pass: `{task['test_cmd']}`. Run it yourself before finishing.")
    if feedback:
        parts.append(f"## Feedback from attempt {iteration - 1} (fix this first)\n{feedback}")
    parts.append("## Rules\n- Work only inside this repository.\n- Do not commit; Foreman commits for you."
                 "\n- Do not delete tests to make them pass.\n- Keep changes focused on the goal.")
    return "\n\n".join(parts)


def review(llm: LLM, task: dict, plan: dict, diff: str, test_out: str, mem: str = "") -> dict:
    verdict = llm.chat_json("reviewer", [
        {"role": "system", "content": REVIEWER_SYSTEM},
        {"role": "user", "content": f"Goal:\n{task['goal']}\n\nAcceptance:\n"
                                    f"{json.dumps(plan.get('acceptance', []))}\n\n{mem}\n\nTest output:\n"
                                    f"{test_out[-3000:]}\n\nDiff:\n{diff}"},
    ])
    if verdict.get("verdict") not in ("approve", "revise"):
        verdict = {"verdict": "revise", "feedback": verdict.get("_unparsed", "reviewer reply unreadable")[:2000]}
    return verdict


def visual_check(cfg: Config, llm: LLM, db: DB, task: dict, wt: str, iteration: int) -> tuple[bool, str]:
    shot = str(cfg.path("logs") / f"task-{task['id']}-iter-{iteration}.png")
    ok, info = workers.take_screenshot(wt, task["screenshot_cmd"], shot)
    if not ok:
        return False, info
    verdict = llm.chat_json("vision", [
        {"role": "system", "content": VISION_SYSTEM},
        image_message(f"Expectation:\n{task['visual_expect'] or task['goal']}", [shot]),
    ], max_tokens=1024)
    passed = verdict.get("verdict") == "pass"
    db.log(task["id"], "look", f"{'PASS' if passed else 'FAIL'} ({shot})\n{verdict.get('feedback', '')}")
    return passed, verdict.get("feedback", "") or str(verdict.get("_unparsed", ""))[:1000]


def _finish(cfg: Config, llm: LLM, db: DB, task: dict, outcome: str) -> None:
    lessons = memory.record(cfg, llm, task, outcome, _history(db, task["id"]))
    if lessons:
        db.log(task["id"], "info", "lessons recorded:\n" + "\n".join(f"- {l}" for l in lessons))
    if task.get("epic_id"):
        epics.progress(cfg, db, task["epic_id"])


def run_task(cfg: Config, db: DB, task: dict, llm: LLM | None = None) -> str:
    llm = llm or LLM(cfg)
    tid = task["id"]
    loop = cfg.loop
    max_iters = task["max_iters"] or loop["max_iterations"]
    try:
        branch, wt = gitops.ensure_worktree(task["repo"], cfg.path("root"), tid, task["title"], task["base_branch"])
        db.update(tid, branch=branch, worktree=wt)
        task = db.get(tid)
        db.log(tid, "info", f"worktree {wt} on branch {branch}")

        mem = memory.context(cfg, task["repo"], wt)
        plan = plan_task(cfg, llm, db, task, wt, mem)
        _check(db, tid)
        feedback = _latest_human_feedback(db, tid)
        iteration = task["iteration"]
        model = None

        while iteration < max_iters:
            iteration += 1
            db.update(tid, iteration=iteration)
            new_model = cfg.worker_for_iteration(iteration)
            if new_model != model:
                if model:
                    db.log(tid, "info", f"escalating worker {model} -> {new_model}")
                model = new_model
            started = time.time()
            out = workers.run_harness(cfg, llm, wt, worker_prompt(task, plan, feedback, iteration, mem),
                                      loop["step_timeout_s"], model=model)
            db.log(tid, "work", f"iteration {iteration} with {model} ({time.time() - started:.0f}s)\n{out[-4000:]}")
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

            if task.get("screenshot_cmd"):
                ok, look = visual_check(cfg, llm, db, task, wt, iteration)
                if not ok:
                    feedback = f"Tests pass, but the screenshot check failed:\n{look}"
                    continue

            verdict = review(llm, task, plan, gitops.diff_vs_base(wt, task["base_branch"]), test_out, mem)
            db.log(tid, "review", f"{verdict['verdict']}: {verdict.get('feedback', '')}")
            if verdict["verdict"] != "approve":
                feedback = verdict.get("feedback", "")
                continue

            summary = verdict.get("summary") or verdict.get("feedback", "")
            stat = gitops.diffstat(wt, task["base_branch"])
            if task.get("epic_id"):
                merged, info = epics.merge_task(cfg, db, task)
                if not merged:
                    feedback = f"Your branch conflicts with the epic branch. Rebase-style fix needed:\n{info}"
                    db.log(tid, "error", f"merge into epic failed:\n{info}")
                    gitops.run(["git", "merge", "--no-edit", task["base_branch"]], wt, check=False)
                    continue
                db.update(tid, status="done", result=f"{summary}\n\n{stat}")
                db.log(tid, "info", f"merged into {task['base_branch']}")
                _finish(cfg, llm, db, task, "approved and merged into the epic")
                return "done"
            db.update(tid, status="needs_review", result=f"{summary}\n\n{stat}")
            notify(cfg, f"✅ Task {tid} ready: {task['title']}",
                   f"{summary[:600]}\n\nBranch {branch}, {iteration} iteration(s), last worker {model}.")
            _finish(cfg, llm, db, task, "approved by reviewer")
            return "needs_review"

        db.update(tid, status="failed", result=f"Gave up after {iteration} iterations. Last feedback:\n{feedback}")
        db.log(tid, "error", "iteration budget exhausted")
        notify(cfg, f"❌ Task {tid} stuck: {task['title']}", feedback[:800], priority="high")
        _finish(cfg, llm, db, task, "failed: budget exhausted")
        return "failed"
    except Cancelled:
        db.log(tid, "info", "cancelled by user")
        if task.get("epic_id"):
            epics.progress(cfg, db, task["epic_id"])
        return "cancelled"
    except Exception as e:  # keep the daemon alive no matter what one task does
        log.exception("task %s crashed", tid)
        db.update(tid, status="failed", result=f"crash: {e}")
        db.log(tid, "error", f"crash: {e}")
        notify(cfg, f"💥 Task {tid} crashed: {task['title']}", str(e)[:800], priority="high")
        if task.get("epic_id"):
            epics.progress(cfg, db, task["epic_id"])
        return "failed"


def daemon(cfg: Config, db: DB, once: bool = False) -> None:
    n = db.requeue_stale()
    if n:
        log.info("requeued %d task(s) left running by a previous crash", n)
    llm = LLM(cfg)
    while True:
        for e in db.list_epics(status="planning"):
            log.info("planning epic %s: %s", e["id"], e["title"])
            try:
                epics.plan_epic(cfg, llm, db, e["id"])
            except Exception as ex:
                log.exception("epic %s planning failed", e["id"])
                db.update_epic(e["id"], status="failed", result=f"planning crashed: {ex}")
        task = db.claim_next()
        if task:
            log.info("running task %s: %s", task["id"], task["title"])
            run_task(cfg, db, task, llm)
        elif once:
            return
        else:
            time.sleep(cfg.loop["poll_interval_s"])
