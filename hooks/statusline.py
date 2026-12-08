"""Claude Code status line: model, git branch, context use and cache-read share."""
import json
import subprocess
import sys


def main() -> int:
    try:
        d = json.loads(sys.stdin.buffer.read().decode("utf-8") or "{}")
    except ValueError:
        d = {}
    model = (d.get("model") or {}).get("display_name") or "?"
    ctx = d.get("context_window") or {}
    used = int(ctx.get("used_percentage") or 0)
    usage = ctx.get("current_usage") or {}
    read, made = usage.get("cache_read_input_tokens") or 0, usage.get("cache_creation_input_tokens") or 0
    cwd = (d.get("workspace") or {}).get("current_dir") or d.get("cwd") or "."
    try:
        branch = subprocess.run(["git", "-C", cwd, "symbolic-ref", "--short", "HEAD"], capture_output=True,
                                text=True, timeout=2).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        branch = ""
    color = "\033[31m" if used > 85 else "\033[33m" if used > 60 else "\033[32m"
    parts = [f"\033[36m[{model}]\033[0m"]
    if branch:
        parts.append(f"\033[32m@{branch}\033[0m")
    parts.append(f"{color}ctx {used}%\033[0m")
    if read + made:
        parts.append(f"cache {round(100 * read / (read + made))}%")
    sys.stdout.write(" ".join(parts))
    return 0


if __name__ == "__main__":
    sys.exit(main())
