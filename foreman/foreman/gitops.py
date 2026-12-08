"""Git helpers. Every task works in its own worktree + branch, never on your main branch."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path


def run(cmd: list[str], cwd: str | Path, timeout: int = 120, check: bool = True) -> str:
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    if check and p.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)} failed ({p.returncode}): {p.stderr.strip() or p.stdout.strip()}")
    return p.stdout


def slug(text: str, n: int = 32) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:n] or "task"


def ensure_worktree(repo: str, root: Path, tid: int, title: str, base: str) -> tuple[str, str]:
    branch = f"foreman/{tid}-{slug(title)}"
    wt = root / f"task-{tid}"
    if wt.exists():
        return branch, str(wt)
    existing = run(["git", "branch", "--list", branch], repo).strip()
    if existing:
        run(["git", "worktree", "add", str(wt), branch], repo)
    else:
        run(["git", "worktree", "add", "-b", branch, str(wt), base], repo)
    return branch, str(wt)


def commit_all(wt: str, message: str) -> bool:
    run(["git", "add", "-A"], wt)
    if not run(["git", "status", "--porcelain"], wt).strip():
        return False
    run(["git", "-c", "user.name=Foreman", "-c", "user.email=foreman@localhost",
         "commit", "-q", "-m", message], wt)
    return True


def diff_vs_base(wt: str, base: str, max_chars: int = 60000) -> str:
    d = run(["git", "diff", f"{base}...HEAD"], wt, check=False)
    if len(d) > max_chars:
        d = d[:max_chars] + f"\n... [diff truncated, {len(d)} chars total]"
    return d


def diffstat(wt: str, base: str) -> str:
    return run(["git", "diff", "--stat", f"{base}...HEAD"], wt, check=False).strip()


def file_list(wt: str, limit: int = 400) -> str:
    files = run(["git", "ls-files"], wt, check=False).splitlines()
    more = f"\n... and {len(files) - limit} more" if len(files) > limit else ""
    return "\n".join(files[:limit]) + more


def apply_patch(wt: str, patch: str) -> None:
    p = subprocess.run(["git", "apply", "--whitespace=fix", "--recount", "-"], cwd=wt,
                       input=patch, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"patch did not apply: {p.stderr.strip()}")


def merge_into_base(repo: str, branch: str, base: str) -> str:
    """Fast, conservative merge in the main checkout. Refuses if that checkout is dirty."""
    if run(["git", "status", "--porcelain"], repo).strip():
        raise RuntimeError("main checkout has uncommitted changes; merge by hand")
    current = run(["git", "rev-parse", "--abbrev-ref", "HEAD"], repo).strip()
    if current != base:
        raise RuntimeError(f"main checkout is on {current}, not {base}; merge by hand")
    return run(["git", "merge", "--no-ff", "-m", f"Merge {branch} (Foreman)", branch], repo)
