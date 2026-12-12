"""Small helpers shared by the harness scripts: config, locks, safe files, short logs, agent output."""
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import IO, Callable, TypeVar

T = TypeVar("T")
ROOT = Path(__file__).resolve().parent.parent
RUNS = ROOT / "runs"
JOBS = RUNS / "jobs"
for name in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY", "GIT_PREFIX", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT"):
    os.environ.pop(name, None)  # set when a git hook starts the harness; they would point every other repository at the hook's one
SIGNAL = re.compile(r"^E\s|^- |\S+\.\w+:\d+|\berror\b|fail|refused|Traceback|\w(Error|Exception)\b", re.I)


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


def agent_reply(text: str) -> tuple[str, dict]:
    """Final message and token use from Claude Code or Codex JSON output; plain text is returned as it is."""
    message, use = None, {}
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
        elif isinstance(item, dict) and item.get("type") == "agent_message":
            message = str(item.get("text", ""))
        if isinstance(data.get("usage"), dict):
            use = {k: n for k, n in data["usage"].items() if k.endswith("tokens") and isinstance(n, int)}
            if "total_cost_usd" in data:
                use["usd"] = data["total_cost_usd"]
    return text if message is None else message, use
