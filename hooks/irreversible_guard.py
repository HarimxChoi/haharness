"""PreToolUse (shell): block irreversible deletion, sync-with-delete and history rewrites unless an approval names the exact path."""
import json
import re
import sys
from datetime import datetime, timezone

from _common import APPROVALS, block, command_of, read_input

PATTERNS = [
    r"\brclone\s+(delete|deletefile|purge|rmdirs?|move|moveto|sync|dedupe|cleanup)\b",
    r"\baws\s+s3\s+(rm|rb)\b|\baws\s+s3\s+sync\b.*--delete",
    r"\bgsutil\s+(-m\s+)?(rm|rb)\b|\bgcloud\s+storage\s+(rm|buckets\s+delete)\b",
    r"\bazcopy\s+(remove|sync\b.*--delete-destination)",
    r"\bssh\b.*\brm\s+-[a-z]*(rf|fr)",
    r"\brm\s+-[a-z]*(rf|fr)[a-z]*\b",
    r"\bshutil\.rmtree\b|\bRemove-Item\b.*-Recurse|\b(rd|rmdir)\s+/s\b|\bdel\s+/s\b",
    r"\bgit\s+(push\b.*(\s-f\b|--force|--delete|\s:\S)|reset\s+--hard|clean\s+-[a-z]*[dfx]|branch\s+-D\b|filter-(branch|repo)\b|stash\s+clear\b)",
    r"\b(mkfs(\.\w+)?|diskpart|format\s+[a-z]:)|\bdd\s+if=.*\bof=/dev/",
    r"\bdocker\s+(system|volume|image)\s+prune\b",
]


def approvals() -> list[dict]:
    if not APPROVALS.is_dir():
        return []
    now = datetime.now(timezone.utc)
    out = []
    for f in APPROVALS.glob("*.json"):
        try:
            rec = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        exp = rec.get("expires_utc")
        if rec.get("status") == "approved" and (not exp or datetime.fromisoformat(exp.replace("Z", "+00:00")) > now):
            out.append(rec)
    return out


def approved(cmd: str) -> bool:
    return any(p and p in cmd for rec in approvals() for p in rec.get("exact_paths", []))


def main() -> int:
    cmd = command_of(read_input())
    hit = next((p for p in PATTERNS if re.search(p, cmd, re.I)), None)
    if hit and not approved(cmd):
        return block("Blocked an irreversible command. Ask the user for explicit, path-specific approval, then "
                     f"record it as {APPROVALS}/<id>.json with status 'approved' and the exact paths "
                     "(optional expires_utc), and retry.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
