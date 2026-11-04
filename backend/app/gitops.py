"""Commits Test Pilot's output to a local branch in the app repo without touching the user's checkout:
the branch lives in its own git worktree under data/worktrees/. Never pushes."""
from __future__ import annotations

import subprocess
from pathlib import Path


class GitError(Exception):
    pass


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=120)
    if check and r.returncode != 0:
        raise GitError(f"git {' '.join(args[:3])}: {(r.stderr or r.stdout).strip()[:400]}")
    return r


def commit_to_branch(repo: Path, branch: str, base: str, worktree: Path, files: dict[str, str], message: str) -> dict:
    """Writes `files` (repo-relative path -> text) on `branch` and commits them if anything changed.
    Returns {branch, worktree, commit (or None when nothing changed), created (branch is new)}."""
    if _git(repo, "rev-parse", "--is-inside-work-tree", check=False).returncode != 0:
        raise GitError(f"{repo} is not a git repository")
    created = False
    if not (worktree / ".git").exists():
        _git(repo, "worktree", "prune")
        worktree.parent.mkdir(parents=True, exist_ok=True)
        if _git(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", check=False).returncode == 0:
            _git(repo, "worktree", "add", str(worktree), branch)
        else:
            _git(repo, "worktree", "add", "-b", branch, str(worktree), base or "HEAD")
            created = True
    for rel, text in files.items():
        p = worktree / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    _git(worktree, "add", "--", *files.keys())
    if _git(worktree, "diff", "--cached", "--quiet", check=False).returncode == 0:
        head = _git(worktree, "rev-parse", "--short", "HEAD").stdout.strip()
        return {"branch": branch, "worktree": str(worktree), "commit": None, "head": head, "created": created}
    _git(worktree, "commit", "-m", message)
    sha = _git(worktree, "rev-parse", "--short", "HEAD").stdout.strip()
    return {"branch": branch, "worktree": str(worktree), "commit": sha, "head": sha, "created": created}
