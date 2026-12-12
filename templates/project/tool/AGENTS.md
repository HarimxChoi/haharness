# Project: <name>

Public package or tool (CLI, library, MCP server). Shared operator priors come from the user's global instructions; this file wins on conflict.

## Commands
- Tests: `<fill in>`
- Build: `<fill in>`

## Rules
- Semantic versioning; breaking change means a major bump, recorded in CHANGELOG.md.
- Lifecycle hooks idempotent; validate any URL input against SSRF.
- No network calls in unit tests; use fixtures.
- No hardcoded credentials; use environment variables or config files.
- CI green before release; publishing needs explicit confirmation.

## Autonomous work
- `harness.json` names lanes, limits, GPUs and checks; fill it in first. Use the `auto-loop` skill.
- Queue experiments and agent tasks with `python harness/run_queue.py`; do not poll or wait in a conversation.
- `python harness/verify.py` passes before anything is called done.
- Agents do not edit `harness/`, `harness.json` or `runs/`.
