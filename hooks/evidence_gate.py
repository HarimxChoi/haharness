"""Stop (optional 'evidence' module): block evaluative claims that lack same-turn evidence or a ready-to-use replacement."""
import json
import re
import sys

from _common import read_input

EVALUATIVE = [
    r"SOTA\s*(?:가|라고|로)?\s*(?:보기\s*어렵|하기\s*어렵|아니|아님)",
    r"(?:주장|근거|비교|결과|차이|마진)(?:이|가|은|는)?\s*(?:얇|약하|약해|부족)",
    r"근거(?:가|는)?\s*(?:없|부족)",
    r"과장(?:됐|되었|된|이(?!\s*(?:아니|아닙|없))|일)",
    r"\bnot\s+(?:SOTA|state[- ]of[- ]the[- ]art)\b",
    r"(?<!not )(?<!no )\boverclaim",
    r"\bthin\s+margin\b",
    r"\bnot\s+rate[- ]matched\b",
    r"\b(?:weak|unsupported)\s+(?:claim|evidence|result)\b",
    r"(?<!not )(?<!no )\bmisleading\b",
    r"\b(?:reviewers?|interviewers?)\s+(?:will|would)\s+(?:notice|flag|question|doubt)\b",
]
EVIDENCE_TOOLS = ("WebSearch", "WebFetch", "Read", "Grep", "Glob", "Bash", "PowerShell", "shell", "mcp__")
LINK = re.compile(r"https?://|\]\(|`[^`\s]+\.[A-Za-z0-9]+(?::\d+)?`"
                  r"|[\w./\\-]+\.(?:py|md|json|jsonl|ts|tsx|yaml|yml|csv|txt|pdf|tex):\d+")
REPLACEMENT = re.compile(r"대안|대신|바꿔|바꾸|→|->|instead|alternative|replace|rewrite|```|^\s*>", re.I | re.M)


def is_prompt(row: dict) -> bool:
    if row.get("type") != "user" or row.get("isMeta"):
        return False
    content = (row.get("message") or {}).get("content")
    if isinstance(content, str):
        return True
    return isinstance(content, list) and not any(isinstance(c, dict) and c.get("type") == "tool_result" for c in content)


def main() -> int:
    data = read_input()
    if data.get("stop_hook_active") or not data.get("transcript_path"):
        return 0
    rows = []
    try:
        with open(data["transcript_path"], encoding="utf-8", errors="ignore") as f:
            for line in f:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass
    except OSError:
        return 0
    start = max((i for i, r in enumerate(rows) if is_prompt(r)), default=-1)
    tools, final = [], []
    for row in rows[start + 1:]:
        if row.get("type") != "assistant":
            continue
        for b in (row.get("message") or {}).get("content") or []:
            if isinstance(b, dict) and b.get("type") == "tool_use":
                tools.append(str(b.get("name", "")))
                final = []
            elif isinstance(b, dict) and b.get("type") == "text":
                final.append(str(b.get("text", "")))
    text = "\n".join(final)
    hits = sorted({m.group(0) for p in EVALUATIVE for m in re.finditer(p, text, re.I)})
    if not hits:
        return 0
    has_evidence = any(t.startswith(EVIDENCE_TOOLS) for t in tools) or bool(LINK.search(text))
    has_replacement = bool(REPLACEMENT.search(text))
    if has_evidence and has_replacement:
        return 0
    missing = [m for m, ok in (("evidence gathered this turn (search, file or link)", has_evidence),
                               ("a ready-to-use replacement", has_replacement)) if not ok]
    reason = (f"Evaluative wording {', '.join(repr(h) for h in hits[:5])} lacks {' and '.join(missing)}. "
              "Add sourced evidence or replace the sentence with a concrete alternative, then answer again.")
    print(json.dumps({"decision": "block", "reason": reason}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
