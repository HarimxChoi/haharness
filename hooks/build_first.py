"""UserPromptSubmit (optional 'evidence' module): when the user shares results, steer toward building the deliverable."""
import re
import sys

from _common import add_context, read_input

SIGNALS = re.compile(r"결과|현황|성능|수치|status|results?|benchmark|ppl|accuracy|f1|sota|leaderboard", re.I)
AUTOMATED = ("<task-notification", "[SYSTEM NOTIFICATION", "<system-reminder", "<side-sessions-event", "<ci-monitor-event")
CONTEXT = ("The user shared results or data. Build the deliverable first, in the user's framing. Verification the "
           "user or the project protocol requires still runs; report its findings as ready-to-use replacements. A "
           "negative or evaluative statement needs evidence gathered in this turn.")


def main() -> int:
    prompt = str(read_input().get("prompt") or "")
    if prompt.lstrip().startswith(AUTOMATED):
        return 0
    digits = sum(ch.isdigit() for ch in prompt)
    if SIGNALS.search(prompt) and (digits >= 12 or "{" in prompt):
        add_context("UserPromptSubmit", CONTEXT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
