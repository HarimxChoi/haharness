"""Agent tasks: pick the agent, write a short brief, work in a separate copy of the project, merge only work that passes."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import suppress
from pathlib import Path
from typing import Callable

from common import JOBS, ROOT, RUNS, hold, log_digest

CACHES = ("__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", ".lake", ".ipynb_checkpoints", "node_modules")
WORK = ["--", ".", ":(exclude,glob)run[s]/**", *(f":(exclude,glob)**/{name}/**" for name in CACHES)]  # never work; git refuses a plain name that is also ignored
BULK = 200 << 20
SAME = ["-c", "core.autocrlf=input", "-c", "core.eol=lf", "-c", "core.safecrlf=false"]  # one rule for line ends, whatever the user set
GATE = "python harness/verify.py --no-review"
TREES = Path(tempfile.gettempdir()) / "harness-copies" / hashlib.sha256(str(ROOT).encode()).hexdigest()[:10]
NOBODY = {f"GIT_{who}_{what}": value for who in ("AUTHOR", "COMMITTER") for what, value in (("NAME", "harness"), ("EMAIL", "harness@localhost"))}
PLAN_FORMAT = """Reply with the next jobs, one JSON object per line, or with the single word DONE when the goal is reached.
Experiment: {"id": "lr", "run": "<command> --lr {lr}", "hours": 1, "sweep": {"lr": {"log": [1e-4, 1e-2]}}, "samples": 8}
  each {name} is filled from "sweep"; list several seeds the same way when the command takes a seed, and use no option it does not have
  optional: "gpus": 1, "gpu_gb": "auto", "cpus": 4, "needs": [ids that must succeed], "after": [ids that must end]
Agent task: {"id": "loader", "task": "what to change", "lane": "<lane>", "hours": 1}
Next plan: {"id": "plan-2", "task": "what to decide", "plans": true, "hours": 0.3, "after": ["lr"], "show": "python harness/run_queue.py results loss"}
"""


# ---------- git without touching the user's branch or index ----------
def git(folder: Path, *args: str, text: str | None = None, env: dict[str, str] | None = None) -> str:
    r = subprocess.run(["git", "-C", str(folder), *SAME, *args], input=text, capture_output=True, text=True,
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
    new = {f: (folder / f).stat().st_size for f in git(folder, "ls-files", "-o", "--exclude-standard", "-z", *WORK).split("\0") if f and (folder / f).is_file()}
    if sum(new.values()) > BULK:
        big = max(new, key=lambda f: new[f])
        raise RuntimeError(f"{sum(new.values()) >> 20} MB of new files that git does not ignore, the largest {big}; add them to .gitignore, and to share if agents need them")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        index = Path(tmp) / "index"
        current = Path(git(folder, "rev-parse", "--path-format=absolute", "--git-path", "index").strip())
        if current.exists():
            shutil.copy2(current, index)
        env = {"GIT_INDEX_FILE": str(index), **NOBODY}
        git(folder, "add", "-A", *WORK, env=env)
        tree = git(folder, "write-tree", env=env).strip()
        return git(folder, "commit-tree", tree, "-p", "HEAD", "-m", "harness snapshot", env=env).strip()


def names(a: str, b: str) -> list[str]:
    return [n for n in git(ROOT, "diff", "--name-only", "--no-renames", "-z", a, b, *WORK).split("\0") if n]


def code_version() -> str:
    """One short hash for all project files except run records and caches; empty when git cannot read them, for example a locked file."""
    if not has_commit():
        return ""
    try:
        frozen = freeze(ROOT)
    except (OSError, RuntimeError) as e:
        print(f"code version not recorded: {e}")
        return ""
    rows = [r for r in git(ROOT, "ls-tree", "-r", "-z", frozen).split("\0") if r and "\truns/" not in r]
    return hashlib.sha256("\0".join(rows).encode()).hexdigest()[:12]


def exact(files: list[str], origin: Path, folder: Path) -> None:
    """Git may check a file out with other line ends than it has in the project; give it its real bytes, so hashes agree."""
    for a, b in ((origin / f, folder / f) for f in files):
        if a.is_file() and b.is_file() and a.stat().st_size != b.stat().st_size \
                and a.read_bytes().replace(b"\r\n", b"\n") == b.read_bytes().replace(b"\r\n", b"\n"):
            shutil.copyfile(a, b)


def carry(files: list[str], source: str, folder: Path, origin: Path | None = None) -> None:
    """Make these files in the folder equal to the snapshot, deletions included."""
    there = set(git(ROOT, "ls-tree", "-r", "--name-only", "-z", source).split("\0"))
    keep = [f for f in files if f in there]
    if keep:
        git(folder, "--literal-pathspecs", "restore", f"--source={source}", "--worktree", "--pathspec-from-file=-", "--pathspec-file-nul", text="\0".join(keep))
    for f in set(files) - there:
        (folder / f).unlink(missing_ok=True)
    if origin:
        exact(keep, origin, folder)


# ---------- one copy per attempt ----------
def link(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt" and source.is_dir():
        import _winapi
        _winapi.CreateJunction(str(source), str(target))
    else:
        target.symlink_to(source, target_is_directory=source.is_dir())


def unlock(again: Callable, path: str, _: object) -> None:
    """Windows does not delete a read-only file; a file still in use stays until the next copy with this name."""
    with suppress(OSError):
        os.chmod(path, 0o700)
        again(path)


def close_copy(tree: Path, shares: list[str]) -> None:
    """Remove a copy; links to shared folders go first, and if one cannot be removed the copy stays."""
    if not tree.exists():
        return
    try:
        for share in shares:
            target = tree / share
            if os.path.lexists(target):
                os.rmdir(target) if os.name == "nt" and target.is_dir() else os.unlink(target)
    except OSError:
        return
    # not "git worktree remove": on Windows it follows folder links and deletes what they point to
    shutil.rmtree(tree, **{"onexc" if sys.version_info >= (3, 12) else "onerror": unlock})
    git(ROOT, "worktree", "prune")


def open_copy(job: dict, n: int, tries: list[dict], config: dict) -> tuple[Path, str, bool]:
    """Fresh copy of the project as it is now; a retry continues from its last work unless those files changed since."""
    base, tree = freeze(ROOT), TREES / f"{job['id']}-a{n}"
    close_copy(tree, config.get("share", []))
    git(ROOT, "worktree", "add", "--detach", "--force", str(tree), base)
    exact(git(tree, "ls-files", "-z").split("\0"), ROOT, tree)
    if (RUNS / "manifest.jsonl").exists():  # the checks of a copy need the finished runs, also when git ignores them
        (tree / "runs").mkdir(exist_ok=True)
        shutil.copy2(RUNS / "manifest.jsonl", tree / "runs")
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


def merge(files: list[str], base: str, result: str, tree: Path, gate: Callable[[], bool]) -> str:
    """Bring finished files into the project, one task at a time; if the project moved, the copy first has to pass with both."""
    while not (lock := hold(RUNS / "merge.lock")):
        time.sleep(0.2)
    try:
        now = freeze(ROOT)
        moved, late = names(base, now), []
        if moved and files and not set(moved) & set(files):
            carry(files, result, tree)
            carry(moved, now, tree, ROOT)
            if not gate():
                return f"passes alone but fails together with newer changes in {', '.join(moved[:8])}"
            late = names(now, freeze(ROOT))
        clash = sorted({*moved, *late} & set(files))
        if clash:
            return f"the project changed the same files meanwhile: {', '.join(clash[:8])}"
        carry(files, result, ROOT, tree)
        return ""
    finally:
        lock.close()


# ---------- what the agent is told, and what it answers ----------
def failures(tries: list[dict]) -> int:
    """Tries that say something about the task; when the model service was down, the task is not to blame."""
    return sum("outage" not in t for t in tries)


def plan_limit(config: dict) -> int:
    return config.get("limits", {}).get("plan_jobs", 50)


def choose(job: dict, lane: dict | None, failed: int) -> str:
    """Agent for the next attempt; a list starts with the first and moves on after each failure."""
    choice = job.get("agent") or (lane or {}).get("agent") or "default"
    return choice if isinstance(choice, str) else choice[min(failed, len(choice) - 1)]


def brief(job: dict, lane: dict | None, config: dict, tries: list[dict], kept: bool, shown: str) -> str:
    text = f"{job['task']}\n\n"
    if job.get("plans"):
        lanes = "; ".join(f"{one['id']} ({one['job']})" for one in config["lanes"])
        text += (f"{PLAN_FORMAT}Every command must be a single one that starts with one of: {'; '.join(config['plan_runs']) or 'none, plan agent tasks only'}.\n"
                 f"Lanes: {lanes}. GPUs: {config.get('resources', {}).get('gpus', [])}. "
                 f"Use new ids, at most {plan_limit(config)} jobs counting every sweep value and the next plan. Change no files.\n")
    else:
        text += (f"Your part of this project: {lane['job']}\nChange files only under: {', '.join(lane['writes'])}\n"
                 f"Finished when this passes: {job.get('done_when', GATE)}\n"
                 "You work in a private copy; passing work is merged for you. Files that git ignores are in the folder named by PROJECT_ROOT.\n"
                 "Do not start long experiments; name the command in your last lines instead.\n"
                 "End with at most 5 lines: what changed and what is left.\n")
    if shown:
        text += f"\n{shown}\n"
    if tries:
        tail = log_digest(JOBS / job["id"] / f"a{tries[-1]['attempt']}.log", agent=True)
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


def outside(jobs: list[dict], allowed: list[str]) -> list[str]:
    """Planned commands the project did not allow. They would run with the user's rights, outside the planner's sandbox."""
    starts = tuple(f"{a.strip()} " for a in [*allowed, "python harness/run_queue.py results"])
    return [f"{job['id']}: {key} '{text[:80]}' is not a single command that starts with an entry of plan_runs in harness.json"
            for job in jobs for key in ("run", "done_when", "score", "show") if (text := str(job.get(key) or ""))
            and (re.search(r"[;&|<>`$\r\n]", text) or not f"{text} ".startswith(starts))]
