"""Shared helpers for haharness hooks (Claude Code and Codex use the same stdin JSON shape)."""
import json
import re
import sys
from pathlib import Path

HOME = Path.home() / ".haharness"
STATE = HOME / "state"
APPROVALS = HOME / "approvals"


def read_input() -> dict:
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8") or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def command_of(data: dict) -> str:
    ti = data.get("tool_input") or {}
    cmd = ti.get("command") if isinstance(ti, dict) else None
    if isinstance(cmd, list):
        cmd = " ".join(str(c) for c in cmd)
    return re.sub(r"[\\`]\n", " ", (cmd or "").replace("\r\n", "\n"))  # a line ending in \ or ` goes on


def add_context(event: str, text: str) -> None:
    print(json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}))


def block(reason: str) -> int:
    print(reason, file=sys.stderr)
    return 2
