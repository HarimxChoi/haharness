"""Small helpers shared by the harness scripts: config, locks, safe files, processes, short logs, agent output."""
import json
import os
import re
import signal
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path
from typing import IO, Callable, TypeVar

T = TypeVar("T")
ROOT = Path(__file__).resolve().parent.parent
RUNS = ROOT / "runs"
JOBS = RUNS / "jobs"
for name in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY", "GIT_PREFIX", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT"):
    os.environ.pop(name, None)  # set when a git hook starts the harness; they would point every other repository at the hook's one
SIGNAL = re.compile(r"^E\s|^- |\S+\.\w+:\d+|\berror\b|fail|refused|Traceback|\w(Error|Exception)\b", re.I)
OWN_FAULT = re.compile(r"\b(400|413)\b|context window|too (long|large)", re.I)  # the service works; this one request was bad


def load() -> dict:
    return json.loads((ROOT / "harness.json").read_text(encoding="utf-8"))


def patient(action: Callable[[], T]) -> T:
    """Windows refuses to replace a file while another process reads it, and the reverse; try again for a few seconds."""
    for _ in range(100):
        try:
            return action()
        except PermissionError:
            time.sleep(0.05)
    return action()


def save(path: Path, data: object) -> None:
    """Write JSON so that readers see the old file or the new one, never half of it."""
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    patient(lambda: tmp.replace(path))


def command(text: str) -> str:
    """Run project scripts with the interpreter that runs this file."""
    return f'"{sys.executable}" {text[7:]}' if text.startswith("python ") else text


def digest(text: str, limit: int = 12) -> list[str]:
    """The few lines of a long log that say what went wrong."""
    lines = list(dict.fromkeys(line.strip()[:200] for line in text.splitlines() if line.strip()))
    hits = [line for line in lines if SIGNAL.search(line)]
    keep = {*hits[:limit - 2], *lines[-2:]} if hits else set(lines[-limit:])
    return [line for line in lines if line in keep]


def log_digest(path: Path, limit: int = 12, agent: bool = False) -> list[str]:
    """Digest of one attempt's log, without its final reason and without an agent's JSON events."""
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines() if path.exists() else []
    return digest("\n".join(x for x in lines if not x.startswith("refused: ") and not (agent and x.startswith('{"'))), limit)


def hold(path: Path) -> IO | None:
    """OS lock that disappears with its process; None while another process has it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    f = path.open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def held(path: Path) -> bool:
    lock = hold(path)
    if lock:
        lock.close()
    return lock is None


def read(path: Path) -> dict:
    return json.loads(patient(lambda: path.read_text(encoding="utf-8")))


def rows(path: Path) -> list[dict]:
    """Records in a JSONL file; none when it is missing, and a line cut short by a crash is left out."""
    out = []
    for line in path.read_text(encoding="utf-8").splitlines() if path.exists() else []:
        with suppress(ValueError):
            out.append(json.loads(line))
    return out


def family(pid: int) -> list[int]:
    """Process IDs of a process and everything it started, on Linux and macOS."""
    table = [tuple(map(int, line.split())) for line in subprocess.run(["ps", "-A", "-o", "pid=,ppid="], capture_output=True, text=True).stdout.splitlines()]
    out = [pid]
    for parent in out:
        out += [child for child, above in table if above == parent]
    return out


def kill_tree(proc: subprocess.Popen, group: bool) -> None:
    """End a command and what it started; without its own group its children are looked up, so the caller's group stays whole."""
    if os.name == "nt":
        if proc.poll() is None:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
        return
    targets = [-proc.pid] if group else family(proc.pid) if proc.poll() is None else []
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for target in targets:
            with suppress(ProcessLookupError, PermissionError):  # macOS says "not permitted" when only ended processes are left
                os.kill(target, sig)
        deadline = time.time() + 20
        while proc.poll() is None and time.time() < deadline:
            time.sleep(0.2)


def execute(text: str, log: IO, hours: float, cwd: Path = ROOT, env: dict[str, str] | None = None, stdin: Path | None = None,
            lock: IO | None = None) -> int | str:
    """Run a command and end everything it started; with a lock it gets its own process group, which keeps the lock held."""
    own = {"start_new_session": True, "pass_fds": (lock.fileno(),)} if lock and os.name != "nt" else {}
    with (stdin or Path(os.devnull)).open("rb") as source:
        proc = subprocess.Popen(command(text), shell=True, cwd=cwd, stdin=source, stdout=log, stderr=subprocess.STDOUT, env=env, **own)
        try:
            return proc.wait(timeout=hours * 3600)
        except subprocess.TimeoutExpired:
            return "time limit"
        finally:
            kill_tree(proc, bool(own))


def agent_reply(text: str) -> tuple[str, dict, str]:
    """Final message, token use, and how the model service itself failed, from Claude Code or Codex JSON output; plain text is the message."""
    message, use, trouble = None, {}, ""
    for line in text.splitlines():
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if not isinstance(data, dict):
            continue
        item = data.get("item")
        if isinstance(data.get("result"), str) or data.get("errors"):
            message = data.get("result") or "; ".join(map(str, data.get("errors") or []))
            trouble = f"{data.get('api_error_status') or ''} {message}".strip() if data.get("terminal_reason") == "api_error" else ""
        elif data.get("type") == "turn.failed":
            trouble = message = str((data.get("error") or {}).get("message"))
        elif isinstance(item, dict) and item.get("type") == "agent_message":
            message = str(item.get("text", ""))
        if isinstance(data.get("usage"), dict):
            use = {k: n for k, n in data["usage"].items() if k.endswith("tokens") and isinstance(n, int)}
            if "total_cost_usd" in data:
                use["usd"] = data["total_cost_usd"]
    return text if message is None else message, use, "" if OWN_FAULT.search(trouble) else trouble
