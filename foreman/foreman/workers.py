"""Run a coding harness (OpenCode, Aider, Claude Code, or built-in diff mode) in a worktree."""
from __future__ import annotations

import os
import re
import subprocess
import tempfile

from . import gitops
from .config import Config
from .llm import LLM


def run_harness(cfg: Config, llm: LLM, wt: str, prompt: str, timeout: int) -> str:
    spec = cfg.harness
    model = cfg.role_model("worker")
    if spec["name"] == "builtin" or not spec.get("cmd"):
        return _builtin(llm, wt, prompt)

    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as f:
        f.write(prompt)
        prompt_file = f.name
    subs = {"prompt": prompt, "prompt_file": prompt_file, "model": model,
            "base_url": cfg.base_url, "api_key": cfg.api_key}
    cmd = [part.format(**subs) for part in spec["cmd"]]
    env = os.environ.copy()
    for k, v in (spec.get("env") or {}).items():
        env[k] = str(v).format(**subs)
    try:
        p = subprocess.run(cmd, cwd=wt, env=env, capture_output=True, text=True, timeout=timeout,
                           input=prompt if spec.get("stdin") else None)
        out = (p.stdout or "") + ("\n[stderr]\n" + p.stderr if p.stderr else "")
        return f"exit={p.returncode}\n{out[-8000:]}"
    except subprocess.TimeoutExpired:
        return f"harness timed out after {timeout}s"
    finally:
        os.unlink(prompt_file)


BUILTIN_SYSTEM = """You are a careful software engineer working in a git repository.
Reply with ONE unified diff (git format, paths relative to the repo root, a/ and b/ prefixes)
inside a ```diff fenced block, then one short paragraph saying what you changed. To create a
file use --- /dev/null. Make the smallest change that completes the task."""


def _repo_context(wt: str, budget: int = 60000) -> str:
    """File list plus the current contents of small text files, smallest first, within budget."""
    names = gitops.run(["git", "ls-files"], wt, check=False).splitlines()
    out = ["Repository files:\n" + gitops.file_list(wt, limit=300)]
    used = len(out[0])
    sized = []
    for n in names:
        p = os.path.join(wt, n)
        try:
            sized.append((os.path.getsize(p), n))
        except OSError:
            pass
    for size, n in sorted(sized):
        if used + size > budget:
            break
        try:
            body = open(os.path.join(wt, n), encoding="utf-8").read()
        except (UnicodeDecodeError, OSError):
            continue
        out.append(f"=== {n} ===\n{body}")
        used += size
    return "\n\n".join(out)


def _builtin(llm: LLM, wt: str, prompt: str) -> str:
    text = llm.chat("worker", [
        {"role": "system", "content": BUILTIN_SYSTEM},
        {"role": "user", "content": f"{_repo_context(wt)}\n\n{prompt}"},
    ], max_tokens=16384)
    m = re.search(r"```(?:diff|patch)?\s*\n(.*?)```", text, flags=re.S)
    if not m:
        return "worker returned no diff:\n" + text[-2000:]
    try:
        gitops.apply_patch(wt, m.group(1))
        return "patch applied:\n" + text[-2000:]
    except RuntimeError as e:
        return f"{e}\n{text[-2000:]}"


def run_tests(wt: str, test_cmd: str | None, timeout: int) -> tuple[bool, str]:
    if not test_cmd:
        return True, "(no test command; skipped)"
    try:
        p = subprocess.run(test_cmd, cwd=wt, shell=True, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, f"tests timed out after {timeout}s"
    out = (p.stdout + "\n" + p.stderr).strip()
    return p.returncode == 0, f"exit={p.returncode}\n{out[-6000:]}"
