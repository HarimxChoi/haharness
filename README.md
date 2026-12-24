# haharness

One repository that configures **Claude Code** and **Codex** the same way on Windows, macOS and Linux: shared operator instructions, guard hooks, subagents, skills, token-efficient defaults, and a research workflow for projects that aim at a published state of the art.

```bash
git clone https://github.com/HarimxChoi/haharness
cd haharness
python install.py --dry-run     # show what would change
python install.py               # install for every agent found on this machine
```

`install.sh` and `install.ps1` are thin wrappers around `install.py`. Python 3.11+ is the only requirement. Rerun the installer after `git pull`; it is idempotent and backs up every file it changes to `~/.haharness/backups/<timestamp>/`.

## What gets installed

| Piece | Claude Code | Codex |
| --- | --- | --- |
| Shared instructions (`core/instructions.md` + your `~/.haharness/local.md`) | managed block in `~/.claude/CLAUDE.md` | managed block in `~/.codex/AGENTS.md` |
| Guard hooks (attribution, irreversible actions) | `~/.claude/settings.json` hooks | `~/.codex/hooks.json` |
| Loop detector, unfinished-todo gate, optional evidence gate | settings hooks | loop detector in `hooks.json` |
| Subagents | `Explore` on Sonnet, `verifier-runner` on Haiku, `research-verifier` | `verifier-runner`, `research-verifier` TOML agents |
| Skills (`sota-research`, `auto-loop`, `commit-style`, `recover-mode`, `prevent-mode`, `gepa-reflection`, `live-swe-reflection`, `grounded-writing`, `ko-report-grounded`) | `~/.claude/skills/` | `~/.agents/skills/` |
| Execution rules | permission deny list | `~/.codex/rules/haharness.rules` |
| Commands, rules, status line | `/commit`, `/reflect`, `/skills`; path-scoped Markdown, Python, LaTeX rules; model, branch, context and cache status line | |
| Token defaults | default effort, no background suggestion or recap calls, compaction window back to automatic | model-default effort with an escalation profile, compaction limit back to default |

Hook scripts, tools and templates are copied to `~/.haharness/`, so the clone can move or be deleted after installation. Codex asks you to review new hooks once in `/hooks`.

## Configure without forking

Everything personal stays outside the repository in `~/.haharness/`:

| File | Purpose |
| --- | --- |
| `config.json` | Which agents and modules to install (`guards`, `loop`, `pending_todos`, `evidence`, `statusline`, `tokens`), whether instructions are a managed block or replace the whole file, the Codex escalation profile, and legacy hooks or skills to retire. Created with defaults on first install; see `examples/config.json`. |
| `local.md` | Your own instruction lines (language, domain, writing routes), appended inside the managed block. See `examples/local.md`. |
| `claude.settings.json` | Extra Claude Code settings merged after the repo defaults. |
| `writing/` | Your own writing examples and style rules, read by `grounded-writing` and `ko-report-grounded`. See `examples/writing/README.md`. |
| `denylist.txt` | Private terms the sanitizer must never let into a public commit. See `examples/denylist.txt`. |
| `approvals/*.json` | Path-specific approvals for irreversible commands. |

`python install.py --agents claude` limits the run to one agent. `python install.py --uninstall` removes the managed blocks and hooks; anything else can be restored from the backups.

## Guards

The guard hooks enforce only what must never depend on a prompt: no AI attribution in commits, branches or PRs, and no irreversible deletion, sync-with-delete, history rewrite or disk formatting unless an approval record names the exact path. A delete command may name only approved paths; text that merely mentions such a command, as in a commit message or a search, passes:

```json
{"status": "approved", "exact_paths": ["remote:bucket/tmp-run-42"], "expires_utc": "2030-01-01T00:00:00Z", "note": "approved in chat"}
```

Research candidates are never blocked by hooks; instructions forbid assistant-invented pass or kill thresholds.

## Research projects aiming at state of the art

```bash
python ~/.haharness/tools/new_project.py --profile research my-project
```

Profiles: `research`, `ml`, `tool`, `readonly`. The research profile adds a target card, preregistration template, decision log, status-only claim list, run manifest, evaluator directory and `tools/eval_gate.py`, a logged entry point that refuses held-out scoring when evaluator hashes changed, the preregistration is not committed, or an arm used its test budget, and that logs each evaluation before its score can be seen. The `sota-research` skill walks through the stages: target card, reproduced baseline, hardened evaluator, proxy search on search data, one-shot selection, locked test, verified paper with generated numbers and citations.

## Autonomous research and production work

The `research`, `ml` and `tool` profiles add `harness/`, a small engine of standard-library scripts, and `harness.json`, the part each project fills in: lanes, limits, GPUs and checks. Run the same command on an existing project to add them; nothing is overwritten, and the commands of installed agents are filled in. `new_project.py --update my-project` later replaces only the scripts.

| Script | Job |
| --- | --- |
| `run_queue.py` | Runs experiments and agent tasks unattended: retries, time limits, waiting out rate limits, resume after a crash, sweeps, whole or shared GPUs, packed runs, CPU cores |
| `agents.py` | Gives each agent task its own copy of the project and merges only work that passes; per-lane agents, stronger agent after a failure, best of several attempts, planning tasks limited to commands you list |
| `verify.py` | Runs checks in stages, side by side within a stage; skips unchanged ones; prints a few lines; calls a reviewer only after the scripts pass and only for changed files |
| `compare.py` | Recomputes "A beats B" claims from run records with several tests, corrected for the number of arms tried (needs NumPy and SciPy); optional `repeats` (mean, first, last) for repeated runs of a cell and `primary` for preregistered arms judged on their own pairs |
| `lean_check.py` | Checks claims proved in Lean 4 against a locked statement and lists hidden assumptions (`--lean` adds the package; needs Lean) |
| `harness_lint.py` | Checks the config: no overlapping lanes, protected files stay protected, supported claims have evidence |

An agent is needed only to decide and to write code; waiting, running and checking use no tokens. The `auto-loop` skill explains the loop and when to use which option.

## Token use on the cost–quality frontier

| Kind | Setting | Why |
| --- | --- | --- |
| Free | Stable cache prefix: set model and effort at session start, clear context between unrelated tasks | Caching cuts cost sharply with identical outputs |
| Free | Deferred tools, few connectors, CLIs over MCP servers | Tool search cut definitions about 85% and improved selection |
| Free | Short human-written instruction files | Generated context files raised cost without helping |
| Free | No prompt-suggestion or away-summary calls | Background calls with no task effect |
| Trade-off | Effort at the model default, escalate after a verified failure (`codex --profile deep`, `/effort` in Claude Code) | Escalation matched fixed top effort at lower cost; more effort is not always better |
| Trade-off | Automatic compaction window instead of a 1M override | Cheaper later turns; long contexts degrade quality |
| Trade-off | Search and test-running subagents on cheaper models | Judge by cost per verified task |
| Avoid | Max effort everywhere, large tool sets loaded up front, generated instruction files, splitting sequential work across agents | Measured cost increases or quality losses |

Sources and caveats: [skills/sota-research/references/evidence.md](skills/sota-research/references/evidence.md).

## Contributing

Enable the pre-commit gate with `git config core.hooksPath .githooks`. It runs the tests and `tools/check_sanitized.py`, which blocks emails, user paths, IP addresses, tokens, cloud object IDs and the private terms in your `~/.haharness/denylist.txt`. CI runs the same checks on Windows, macOS and Linux.

## License

MIT
