# Working on haharness

This repo is a public, generic operator layer. Nothing machine-, person- or project-specific belongs here; that goes in the user's untracked `~/.haharness/` overlay.

- Run `python -B -m unittest discover -s tests` and `python -B tools/check_sanitized.py` before every commit (the `.githooks/pre-commit` hook does both; enable it with `git config core.hooksPath .githooks`).
- Hooks are standard-library Python 3.11+, run on Windows, macOS and Linux, and must work with both Claude Code and Codex stdin JSON (`tool_name`, `tool_input.command`, `prompt`, `transcript_path`).
- Hooks block with exit code 2 and a reason on stderr, or print `hookSpecificOutput` JSON; they never print on success.
- The installer must stay idempotent, back up every file it changes, and never delete user content (retire means move to backup).
- Keep `core/instructions.md` short; detail belongs in skills or docs.
- Commit messages: `<category>: <noun phrase>`.
