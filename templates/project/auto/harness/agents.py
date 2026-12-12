"""Agent tasks: pick the agent, write a short brief, work in a separate copy of the project, merge only work that passes."""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Callable

from common import JOBS, ROOT, RUNS, digest, hold

CACHES = {"__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", ".ipynb_checkpoints", "node_modules"}  # by-products, never work
GATE = "python harness/verify.py --no-review"
TREES = Path(tempfile.gettempdir()) / "harness-copies" / hashlib.sha256(str(ROOT).encode()).hexdigest()[:10]
NOBODY = {f"GIT_{who}_{what}": value for who in ("AUTHOR", "COMMITTER") for what, value in (("NAME", "harness"), ("EMAIL", "harness@localhost"))}
PLAN_FORMAT = """Reply with the next jobs, one JSON object per line, or with the single word DONE when the goal is reached.
Experiment: {"id": "lr", "run": "python train.py --lr {lr} --seed {seed}", "hours": 1, "sweep": {"lr": {"log": [1e-4, 1e-2]}, "seed": [0, 1, 2]}, "samples": 8}
  optional: "gpus": 1, "gpu_gb": "auto", "cpus": 4, "needs": [ids that must succeed], "after": [ids that must end]
Agent task: {"id": "loader", "task": "what to change", "lane": "<lane>", "hours": 1}
Next plan: {"id": "plan-2", "task": "what to decide", "plans": true, "hours": 0.3, "after": ["lr"], "show": "python harness/run_queue.py results loss"}
"""


# ---------- git without touching the user's branch or index ----------
def git(folder: Path, *args: str, text: str | None = None, env: dict[str, str] | None = None) -> str:
    r = subprocess.run(["git", "-C", str(folder), "--literal-pathspecs", *args], input=text, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env={**os.environ, **(env or {})})
    if r.returncode:
        raise RuntimeError(f"git {args[0]}: {r.stderr.strip()[-300:]}")
    return r.stdout


def has_commit() -> bool:
    try:
        return bool(git(ROOT, "rev-parse", "--verify", "HEAD"))
    except RuntimeError:
        return False


def freeze(folder: Path) -> str:
    """Commit object with every file as it is now, also uncommitted and new ones, without changing branch or index."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        index = Path(tmp) / "index"
        current = Path(git(folder, "rev-parse", "--path-format=absolute", "--git-path", "index").strip())
        if current.exists():
            shutil.copy2(current, index)
        env = {"GIT_INDEX_FILE": str(index), **NOBODY}
        git(folder, "-c", "core.safecrlf=false", "add", "-A", env=env)
        tree = git(folder, "write-tree", env=env).strip()
        return git(folder, "commit-tree", tree, "-p", "HEAD", "-m", "harness snapshot", env=env).strip()


def names(a: str, b: str) -> list[str]:
    return [n for n in git(ROOT, "diff", "--name-only", "--no-renames", "-z", a, b).split("\0") if n and not CACHES & set(n.split("/"))]


def code_version() -> str:
    """One short hash for all project files except run records and caches."""
    rows = [r for r in git(ROOT, "ls-tree", "-r", "-z", freeze(ROOT)).split("\0")
            if r and not r.split("\t", 1)[1].startswith("runs/") and not CACHES & set(r.split("\t", 1)[1].split("/"))]
    return hashlib.sha256("\0".join(rows).encode()).hexdigest()[:12]


def carry(files: list[str], source: str, folder: Path) -> None:
    """Make these files in the folder equal to the snapshot, deletions included."""
    there = set(git(ROOT, "ls-tree", "-r", "--name-only", "-z", source).split("\0"))
    keep = [f for f in files if f in there]
    if keep:
        git(folder, "restore", f"--source={source}", "--worktree", "--pathspec-from-file=-", "--pathspec-file-nul", text="\0".join(keep))
    for f in set(files) - there:
        (folder / f).unlink(missing_ok=True)


# ---------- one copy per attempt ----------
def link(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt" and source.is_dir():
        import _winapi
        _winapi.CreateJunction(str(source), str(target))
    else:
        target.symlink_to(source, target_is_directory=source.is_dir())


def close_copy(tree: Path, shares: list[str]) -> None:
    """Remove a copy; links to shared folders go first, and if one cannot be removed the copy stays."""
    if not tree.exists():
        return
    try:
        for share in shares:
            target = tree / share
            if os.path.lexists(target):
                os.rmdir(target) if os.name == "nt" and target.is_dir() else os.unlink(target)
        git(ROOT, "worktree", "remove", "--force", str(tree))
    except (OSError, RuntimeError):
        pass


def open_copy(job: dict, n: int, tries: list[dict], config: dict) -> tuple[Path, str, bool]:
    """Fresh copy of the project as it is now; a retry continues from its last work unless those files changed since."""
    base, tree = freeze(ROOT), TREES / f"{job['id']}-a{n}"
    close_copy(tree, config.get("share", []))
    git(ROOT, "worktree", "prune")
    git(ROOT, "worktree", "add", "--detach", "--force", str(tree), base)
    for share in config.get("share", []):
        if (ROOT / share).exists() and not (tree / share).exists():
            link(ROOT / share, tree / share)
    last = tries[-1] if tries else {}
    kept = bool(last.get("files")) and not set(last["files"]) & set(names(last["base"], base))
    if kept:
        carry(last["files"], last["result"], tree)
    return tree, base, kept


def inside(path: str, lane: dict | None) -> bool:
    allowed = [w.replace("\\", "/").strip("/").removeprefix("./") for w in (lane or {}).get("writes", [])]
    return any(path == w or path.startswith(f"{w}/") for w in allowed)


def collect(tree: Path, base: str, lane: dict | None, shares: list[str]) -> tuple[str, list[str], list[str]]:
    """Snapshot of the finished copy, its changed files inside the lane, and those outside it."""
    result = freeze(tree)
    changed = [n for n in names(base, result) if not any(n == s or n.startswith(f"{s}/") for s in shares)]
    return result, [n for n in changed if inside(n, lane)], [n for n in changed if not inside(n, lane)]


def merge(files: list[str], base: str, result: str, gate: Callable[[Path], bool]) -> str:
    """Bring finished files into the project one task at a time; take them out again if the combination fails."""
    while not (lock := hold(RUNS / "merge.lock")):
        time.sleep(0.2)
    try:
        now = freeze(ROOT)
        moved = [n for n in names(base, now) if not n.startswith("runs/")]
        clash = sorted(set(moved) & set(files))
        if clash:
            return f"the project changed the same files meanwhile: {', '.join(clash[:8])}"
        carry(files, result, ROOT)
        if moved and files and not gate(ROOT):
            edited = set(names(result, freeze(ROOT)))  # a file the user changed during the check stays as the user left it
            carry([f for f in files if f not in edited], now, ROOT)
            return f"passes alone but fails together with newer changes in {', '.join(moved[:8])}"
        return ""
    finally:
        lock.close()


# ---------- what the agent is told, and what it answers ----------
def choose(job: dict, lane: dict | None, n: int) -> str:
    """Agent for attempt n; a list starts with the first and moves on after each failure."""
    choice = job.get("agent") or (lane or {}).get("agent") or "default"
    return choice if isinstance(choice, str) else choice[min(n, len(choice)) - 1]


def brief(job: dict, lane: dict | None, config: dict, tries: list[dict], kept: bool, shown: str) -> str:
    text = f"{job['task']}\n\n"
    if job.get("plans"):
        lanes = "; ".join(f"{one['id']} ({one['job']})" for one in config["lanes"])
        text += f"{PLAN_FORMAT}Lanes: {lanes}. GPUs: {config.get('resources', {}).get('gpus', [])}. Use new ids. Change no files.\n"
    else:
        text += (f"Your part of this project: {lane['job']}\nChange files only under: {', '.join(lane['writes'])}\n"
                 f"Finished when this passes: {job.get('done_when', GATE)}\n"
                 "You work in a private copy; passing work is merged for you. Files that git ignores are in the folder named by PROJECT_ROOT.\n"
                 "Do not start long experiments; name the command in your last lines instead.\n"
                 "End with at most 5 lines: what changed and what is left.\n")
    if shown:
        text += f"\nOutput of `{job['show']}`:\n{shown[-3000:]}\n"
    if tries:
        log = JOBS / job["id"] / f"a{tries[-1]['attempt']}.log"
        tail = digest(log.read_text(encoding="utf-8", errors="replace")) if log.exists() else []
        text += f"\nThe last attempt failed: {tries[-1].get('why', '')}\n" + "\n".join(tail) \
            + ("\nIts changes are still in your copy.\n" if kept else "\nYou start again from the current project.\n")
    return text


def planned(reply: str) -> tuple[list[dict], str]:
    """Jobs in a planner's reply, or the reason it cannot be used."""
    rows = []
    for line in (raw.strip() for raw in reply.splitlines()):
        if line.startswith("{"):
            try:
                rows.append(json.loads(line))
            except ValueError as e:
                return [], f"not one JSON object per line ({e}): {line[:120]}"
    if not rows and "DONE" not in reply.split():
        return [], "no jobs and no DONE in the reply"
    return rows, ""
