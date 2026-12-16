"""Logged entry point for held-out evaluation: checks evaluator hashes and a committed preregistration, then runs and logs."""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVAL = ROOT / "eval"
HASHES = EVAL / "hashes.json"
LOG = ROOT / "runs" / "heldout-log.jsonl"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def eval_files() -> dict[str, str]:
    return {p.relative_to(ROOT).as_posix(): sha256(p) for p in sorted(EVAL.rglob("*"))
            if p.is_file() and p != HASHES and "__pycache__" not in p.parts}


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True)


def hash_problems() -> list[str]:
    if not HASHES.exists():
        return ["eval/hashes.json missing; freeze the evaluator with --write-hashes"]
    frozen, now = json.loads(HASHES.read_text(encoding="utf-8")), eval_files()
    return sorted(f"{k}: {'changed' if k in now else 'missing'}" for k in frozen if frozen[k] != now.get(k)) + \
        sorted(f"{k}: not frozen" for k in now if k not in frozen)


def prereg_problems(rel: str) -> list[str]:
    if not (ROOT / rel).is_file():
        return [f"{rel} not found in this project"]
    if git("rev-parse", "--is-inside-work-tree").returncode != 0:
        return []
    if git("ls-files", "--error-unmatch", rel).returncode != 0:
        return [f"{rel} is not committed"]
    if git("diff", "--quiet", "HEAD", "--", rel).returncode != 0:
        return [f"{rel} has uncommitted changes"]
    return []


def allowed(prereg: Path) -> int:
    m = re.search(r"Held-out evaluations allowed per arm:\s*(\d+)", prereg.read_text(encoding="utf-8"))
    return int(m.group(1)) if m else 1


def used(prereg: str, arm: str, split: str) -> int:
    if not LOG.exists():
        return 0
    rows = [json.loads(line) for line in LOG.read_text(encoding="utf-8").splitlines() if line.strip()]
    return sum(r.get("event") != "end" and r["prereg"] == prereg and r["arm"] == arm and r["split"] == split for r in rows)


def record(row: dict) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


@contextmanager
def locked() -> Iterator[None]:
    """Exclusive lock beside the log, held from the budget check to the start record so concurrent calls cannot share one slot."""
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.with_suffix(".lock").open("a+b") as f:
        if os.name == "nt":
            import msvcrt
            while True:  # LK_LOCK gives up after ten seconds; wait on
                f.seek(0)
                try:
                    msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
                    break
                except OSError:
                    continue
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write-hashes", action="store_true")
    ap.add_argument("--check-hashes", action="store_true")
    ap.add_argument("--prereg", type=Path)
    ap.add_argument("--arm")
    ap.add_argument("--split", choices=["test", "selection"], default="test")
    ap.add_argument("cmd", nargs=argparse.REMAINDER)
    a = ap.parse_args()
    if a.write_hashes:
        HASHES.write_text(json.dumps(eval_files(), indent=1) + "\n", encoding="utf-8")
        print(f"froze {len(eval_files())} evaluator files")
        return 0
    problems = hash_problems()
    if a.check_hashes:
        print("\n".join(problems) or "evaluator hashes match")
        return 1 if problems else 0
    cmd = a.cmd[1:] if a.cmd[:1] == ["--"] else a.cmd
    if not (a.prereg and a.arm and cmd):
        ap.error("--prereg, --arm and a command after -- are required")
    path, arm = a.prereg.resolve(), a.arm.strip()  # one spelling, so the same file or arm cannot get a second budget
    key = path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else f"{a.prereg.name} (outside the project)"
    with locked():
        missing = prereg_problems(key)
        problems += missing
        if not missing and a.split == "test" and used(key, arm, a.split) >= allowed(path):
            problems.append(f"arm '{arm}' already used its {allowed(path)} test evaluation(s) under {key}")
        if problems:
            print("refused:\n- " + "\n- ".join(problems), file=sys.stderr)
            return 2
        t0 = time.time()
        run = {"ts": int(t0), "prereg": key, "arm": arm, "split": a.split, "job": os.environ.get("JOB_ID")}
        record({**run, "event": "start", "cmd": cmd, "git_head": git("rev-parse", "HEAD").stdout.strip() or None,  # before any score can be seen
                "eval_digest": hashlib.sha256(json.dumps(eval_files(), sort_keys=True).encode()).hexdigest()})
    rc = subprocess.run(cmd).returncode
    record({**run, "event": "end", "exit": rc, "seconds": round(time.time() - t0, 1)})
    return rc


if __name__ == "__main__":
    sys.exit(main())
