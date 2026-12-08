# Evidence behind the harness (read 2026-12-09)

Paraphrased from primary sources; † marks a figure not confirmed from the primary text. Vendor numbers are labeled as such.

## Harness design

| Source | Date | Finding |
| --- | --- | --- |
| [Claude Code best practices](https://code.claude.com/docs/en/best-practices) | living | Instruction files are advisory; hooks, deny rules, Stop hooks and CI are enforced. Turn a repeatedly missed rule into a hook, but keep the enforced set small. |
| [Claude Code memory](https://code.claude.com/docs/en/memory) | living | Keep each instruction file under ~200 lines; imports do not reduce context cost; contradictory rules resolve arbitrarily. |
| [Effective context engineering](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents) | 2025-09 | Smallest high-signal context; just-in-time retrieval; notes, compaction and subagents. |
| [Harnesses for long-running agents](https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents) | 2025-11 | Progress log, status-only feature list, small commits; failures were early "done" and unverified passes. |
| [Harness design for long-running apps](https://www.anthropic.com/engineering/harness-design-long-running-apps) | 2026-03 | A separate evaluator is easier to make skeptical than self-critique; agree "done" in a file contract first. |
| [OpenAI harness engineering](https://openai.com/index/harness-engineering) | 2026-02 | A large AGENTS.md went stale and crowded context; a ~100-line map plus docs as the system of record worked better, with linters that print fix instructions. |
| [METR reward hacking](https://metr.org/blog/2025-06-05-recent-reward-hacking/) | 2025-06 | Frequent reward hacking on research-engineering tasks; telling the model not to cheat barely helped; fix the scorer. |
| [ImpossibleBench](https://arxiv.org/abs/2510.20270) | 2025-10 | Read-only tests stop test edits but not special-casing; an explicit abort option sharply reduced cheating. |
| Self-preference studies ([1](https://arxiv.org/abs/2404.13076), [2](https://arxiv.org/abs/2508.06709), [3](https://arxiv.org/abs/2604.06996)) | 2024–2026 | Judges favor their own outputs and model family; ensembles reduce but do not remove it. |
| [IFScale](https://arxiv.org/abs/2507.11538), [context rot](https://research.trychroma.com/context-rot), [NoLiMa](https://arxiv.org/abs/2502.05167) | 2025 | Adherence falls with instruction count; models degrade as input grows. |

## Research loops that reached or beat state of the art

| Source | Date | Finding |
| --- | --- | --- |
| [AlphaEvolve](https://arxiv.org/abs/2506.13131) | 2025-06 | Cascaded evaluation, island populations with a diversity archive, fast plus strong model mix. |
| [ShinkaEvolve](https://sakana.ai/shinka-evolve/) | 2025-09 | Parent sampling, near-duplicate rejection and a model bandit each helped sample efficiency. |
| [Tao et al. on AlphaEvolve](https://arxiv.org/abs/2511.02864) | 2025-11 | Scorers were gamed; continuous scores and restricted search spaces fixed it; expert hints mattered. |
| [AIRA-dojo](https://arxiv.org/abs/2507.02554) | 2025-07 | Operators were the bottleneck; validation-based selection closed most of the validation–test gap. |
| [AIRA2](https://arxiv.org/abs/2603.26499) | 2026-03 | Async evolution, one GPU per worker, orchestrator-only scoring on fixed hidden splits; removing that cost 15–20 points. |
| [Simple Baselines](https://arxiv.org/abs/2602.16805) | 2026-02 | Plain sampling matched evolutionary pipelines; search space and domain knowledge dominated; noisy evaluation misled every method. |
| [Evolution or Illusion?](https://arxiv.org/abs/2609.19799) | 2026-09 | Method rankings flip with seed count and budget. |
| [DeepScientist](https://arxiv.org/abs/2509.26603) | 2025-09 | Beat human SOTA on three tasks at large compute; scored idea selection beat random; about half of "complete" reports were timeouts. |
| [AutoSOTA](https://arxiv.org/abs/2604.05550) | 2026-04 | Red-line rules, two-GPU units with a crash-safe queue, forced structural change after three tweaks. |
| [Hacker-fixer loops](https://arxiv.org/abs/2606.08960), [KernelBench-Verified](https://arxiv.org/abs/2607.16241) | 2026 | Attacking and patching the verifier removed exploits; hidden inputs exposed hardcoded bypasses. |
| [Hidden pitfalls](https://arxiv.org/abs/2509.08713) | 2025-09 | Leakage, metric misuse, post-hoc selection; traces plus code catch far more than the paper. |

## Project template and reporting

| Source | Date | Finding |
| --- | --- | --- |
| [Leaderboard Illusion](https://arxiv.org/abs/2504.20879), [saturation](https://arxiv.org/abs/2602.16763) | 2025–2026 | Leaderboards are discovery tools; saturation and hidden contamination are common. |
| [PaperBench](https://arxiv.org/abs/2504.01848) | 2025-04 | Re-run reproduction in a fresh environment; agents often stop early. |
| [NeurIPS checklist](https://neurips.cc/public/guides/PaperChecklist), [ICLR 2027 AI policy](https://iclr.cc/Conferences/2027/AIPolicyForAuthors) | 2026 | Variability and total-compute reporting; AI-use disclosure; hallucinated references are grounds for rejection. |
| [Error bars for evals](https://arxiv.org/abs/2411.00640) | 2024-11 | Clustered standard errors and paired differences. |
| [Jr. AI Scientist](https://arxiv.org/html/2511.04583), [Science or Slop](https://arxiv.org/abs/2610.00531) | 2025–2026 | Agents invented ablations and references; revising only from experiment records closed much of the gap. |
| [showyourwork](https://rodluger.github.io/blog/2021-12-03.html) | 2021 | Rebuilding the paper from scripts in CI doubles as a reproducibility test. |

## Token use on the cost–quality frontier

| Source | Date | Finding |
| --- | --- | --- |
| [Prompt caching study](https://arxiv.org/html/2601.06007v2) | 2026-01 | 41–81% cost reduction with identical outputs; keep the cached prefix stable. |
| [Advanced tool use](https://www.anthropic.com/engineering/advanced-tool-use) | 2025-11 | Deferred tool search cut definitions about 85% and raised selection accuracy (vendor). |
| [Effort ladder](https://arxiv.org/html/2610.34491) | 2026-10 | Starting low and escalating after verified failure matched or beat fixed top effort at lower median cost; more effort is not always better. |
| [Opus 4.5 launch](https://www.anthropic.com/news/claude-opus-4-5) | 2025-11 | Medium effort reached a strong score with far fewer output tokens (vendor, cross-model). |
| [Observation masking](https://arxiv.org/html/2508.21433v3) | 2025-10 | Hiding old tool output halved tokens at equal quality, with one model exception. |
| [Context files](https://arxiv.org/html/2602.11988) | 2026-09 | Generated instruction files raised cost without helping; human-written ones helped slightly. |
| [Multi-agent research system](https://www.anthropic.com/engineering/multi-agent-research-system) | 2025-06 | About 15× tokens; large gains on breadth research; poor fit for sequential coding. |
| [Batch processing](https://platform.claude.com/docs/en/build-with-claude/batch-processing) | living | 50% discount that stacks with caching. |

## Thin or disputed

Whether search policy matters beyond operators; whether long runs overfit or only look noisy; skills versus always-loaded indexes; routers versus the best single model; cross-family review bias measured on grading tasks rather than research code; line-count targets are vendor rules of thumb.
