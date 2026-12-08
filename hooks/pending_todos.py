"""Stop: on the first stop attempt, block if the latest TodoWrite list still has unfinished items."""
import json
import sys

from _common import read_input


def latest_todos(path: str) -> list[dict] | None:
    todos = None
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            for line in f:
                try:
                    content = (json.loads(line).get("message") or {}).get("content")
                except ValueError:
                    continue
                for c in content if isinstance(content, list) else []:
                    if isinstance(c, dict) and c.get("type") == "tool_use" and c.get("name") == "TodoWrite":
                        todos = (c.get("input") or {}).get("todos") or []
    except OSError:
        return None
    return todos


def main() -> int:
    data = read_input()
    if data.get("stop_hook_active") or not data.get("transcript_path"):
        return 0
    pending = [t for t in latest_todos(data["transcript_path"]) or [] if t.get("status") != "completed"]
    if pending:
        items = "; ".join(f"[{t.get('status')}] {str(t.get('content', ''))[:80]}" for t in pending)
        print(json.dumps({"decision": "block", "reason": f"Unfinished todos ({len(pending)}): {items}. "
                          "Finish them or remove them explicitly before stopping."}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
