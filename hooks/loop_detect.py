"""PostToolUse: detect identical repeated tool calls (A,A,A) or a repeated 3-cycle and nudge a change of approach."""
import hashlib
import json
import sys
import time

from _common import STATE, add_context, read_input

KEEP = 50


def main() -> int:
    data = read_input()
    name = str(data.get("tool_name") or "?")
    body = json.dumps(data.get("tool_input") or {}, sort_keys=True, ensure_ascii=False)
    sig = f"{name}|{hashlib.sha1(body.encode('utf-8')).hexdigest()}"
    scope = f"{data.get('session_id') or 'none'}:{data.get('agent_id') or 'main'}"
    STATE.mkdir(parents=True, exist_ok=True)
    log = STATE / f"loop-{hashlib.sha1(scope.encode('utf-8')).hexdigest()[:16]}.jsonl"
    rows = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    rows = (rows + [json.dumps({"ts": int(time.time()), "sig": sig})])[-KEEP:]
    log.write_text("\n".join(rows) + "\n", encoding="utf-8")
    sigs = [json.loads(r)["sig"] for r in rows[-6:]]
    pattern = None
    if len(sigs) >= 3 and sigs[-1] == sigs[-2] == sigs[-3]:
        pattern = "the same call three times"
    elif len(sigs) == 6 and sigs[-3:] == sigs[:3] and len(set(sigs[-3:])) > 1:
        pattern = "the same three-call cycle twice"
    if pattern:
        add_context("PostToolUse", f"[loop-detect] Repeated {pattern} with identical inputs. Step back: name the "
                    "assumption that, if false, changes the path, and try a different approach.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
