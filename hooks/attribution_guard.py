"""PreToolUse (shell): block AI attribution in commit messages, branch names and PR commands."""
import os
import re
import sys

from _common import block, command_of, read_input

TRAILER = (r"(co-authored-by:\s*(claude|codex|chatgpt|copilot|gpt)|\U0001F916\s*generated"
           r"|generated (with|by) \[?(claude|codex|chatgpt)|claude\.ai/code|chatgpt\.com/codex"
           r"|noreply@anthropic\.com|noreply@openai\.com)")
VENDOR = r"(\bclaude[-/]|claude-code|anthropic|\bcodex[-/]|\bopenai\b)"
CHECKS = [
    (rf"\bgit\s+commit\b.*{TRAILER}", "AI attribution in a commit message"),
    (rf"\bgh\s+pr\s+(create|edit)\b.*{TRAILER}", "AI attribution in a PR command"),
    (rf"\bgit\s+(checkout\s+-b|switch\s+-c|branch\s+(?!-[dD])\S*|worktree\s+add)\b[^;|&]*{VENDOR}", "a vendor or tool name in a branch name"),
]


def main() -> int:
    if os.environ.get("HOOK_PROFILE") == "minimal":
        return 0
    cmd = command_of(read_input()).replace("\n", " ; ")
    for pattern, what in CHECKS:
        if re.search(pattern, cmd, re.I):
            return block(f"Blocked: {what}. Commits use '<category>: <noun phrase>' without AI trailers; "
                         "branches use feat/<noun>, fix/<noun> or exp/<noun>.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
