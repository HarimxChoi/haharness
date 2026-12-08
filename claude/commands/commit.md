---
description: Draft a short noun-phrase commit message for the staged changes
---

Apply the `commit-style` skill to the staged changes.

1. Run `git diff --staged --stat`; read `git diff --staged` if the change is not obvious from the stat.
2. Propose one line: `<category>: <noun phrase>` (categories: setup, feat, fix, refactor, research, exp, docs, chore), at most 72 characters, lowercase except proper nouns, no trailing period, no past-tense opening.
3. No AI attribution trailers or tool URLs; the attribution guard blocks them.
4. Show the message, let the user confirm or refine it, then commit.
