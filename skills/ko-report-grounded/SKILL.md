---
name: ko-report-grounded
description: Write or revise a Korean report (design report, progress report, decision memo) from English or Korean source material, so that it reads as good writing a person thought through, not only a well-organized document. Drafts by following the reader's questions, varies the way of writing with a random recipe so several distinct versions can be compared, and keeps facts and the user's hard rules fixed with deterministic checks. Not for chat replies or English documents.
metadata:
  version: "0.3.0"
---

# Korean report that reads like someone thought it through

Aim for good writing, not well-organized writing. Good writing lets the reader follow the author's thoughts and picture the author's situation. That is where its power comes from: the reader imagines and empathizes, and so understands why each choice was made. In practice:

- Each sentence answers the question the previous sentence raised in the reader's mind, so the reader always knows why the next sentence is there.
- The writer is visibly thinking rather than filling slots: what they saw, what they weighed, what worried them, why they settled where they did.
- The reader can see the situation: the input that broke the parser, a small team with a fixed deadline, nobody free to check the answers. Concrete scenes from the sources do this better than abstract summaries.

The situation and the reasoning must be true to the sources and the brief. Never invent an anecdote, a feeling, a test that was not run, or a constraint that does not exist. Structure (tables, headings, compact terms) helps a reader find things, but it does not make prose alive.

[movement.md](references/movement.md) describes how thought moves in good explanatory writing.

## Personal files

A user's own style lives outside this repository, in `~/.haharness/writing/ko-report-grounded/`. Read every file that exists there before drafting:

| File | What it holds |
|---|---|
| `owner-style.md` | The user's hard rules and register, with before/after pairs from their own edits. It outranks this skill. |
| `owner-picks.md` | Recipe levels the user has chosen after reading candidates |
| `movement.md` | Notes on writing the user picked as good |
| `lint.json` | The user's banned patterns; `ko_tone_lint.py` loads it by itself |

The before/after pairs show style, not content. Never copy a fact, name or wording from them into a report unless the report's own sources support it, and never copy them into a public file. If the folder is missing, use the rules in this skill and say that no personal style was found.

## Modes

- **Candidates (default while the style is being learned).** Roll K recipes (K = 3–6, as asked) and write one version per recipe. Return all versions with their recipes in the log, not in the text. Do not rank them; the user reads them.
- **Single.** Roll one recipe, and use the levels in the personal `owner-picks.md` if it exists (it overrides the roll for any factor it names).

## 1. Contract (before anything else)

Read the brief and every source completely. Write private notes, outside the report:

- What the reader must understand or decide, and who the reader is.
- Each mechanism as input → operation → output, and the distinction a reader might confuse.
- Every number with unit, denominator, condition and source label ([A], [F]).
- The state of each claim: measured, designed (설계), inferred (추론), unverified (미확인). State decides the verb: measured → "~했습니다", plan → "~할 예정입니다/~하려 합니다", expectation → "~것으로 보입니다".

## 2. The reader's questions

For each section, write the questions the reader would ask, in the order they would ask them. Usually: what is this step for, what makes it hard, what do we plan, why that, how sure are we, what would change the plan. Each question must arise from the answer before it. A question nobody would ask yet is moved later or dropped; an answer the reader needs before the next question is added even if the source buries it.

## 3. Roll the recipe

`python3 -I scripts/roll_recipe.py --seed <int> --n <K>` prints K recipes. Each recipe fixes one level for every factor: opening move, reader, running example, evidence voice, rhythm, author presence, paragraph length, drafting mode. The levels are described in the script's output; follow them as written. A recipe changes how the text is written, never what it claims.

## 4. Draft

Follow the recipe and the question chain. These hold for every recipe:

1. Plain 합니다체. One hedge per claim, next to it. Plans read as plans; a chosen option reads as one assumption among alternatives.
2. Say what happens before giving it a name. A compact term ("적용 범위") may follow the plain description, never replace it, in running prose. Tables may use the compact term.
3. Begin a sentence from something the reader already has: a word, a case or a question from the sentence before. New information goes toward the end of the sentence.
4. When a claim needs a reason, give the claim, then the reason. Connectives and pointers (그래서, 다만, 그런데, 이런, 이 방식은) are welcome when they carry a real relation; filler ("이를 통해 … 알 수 있습니다" repeated) is not.
5. Explain a technical term the first time, with a concrete example when abstract.
6. No internal process vocabulary (rule numbers, agent names, section numbers of another document, experiment IDs, workspace paths) in running text. Plain description over metaphor and literal translation. The user's own hard rules in `owner-style.md` come on top.
7. Do not compress to look concise. If the reader needs a step to get from one sentence to the next, write the step.

## 5. Read it as the reader, then revise

Read the draft once, start to finish, as the reader in the recipe. Mark every place where (a) you could not tell why a sentence came next, (b) a sentence answered a question you had not asked yet, (c) you had to unpack a label, (d) it sounded translated or written beside the English source. Rewrite those places by going back to the question chain, not by swapping words. Note in the log what you changed and why, in a line each.

## 6. Guardrails (deterministic, pass/fail only)

1. `python3 -I scripts/ko_tone_lint.py --family a <draft>`: every `a_hard` count must be 0. The soft counts and sentence statistics are information only; do not edit to move them.
2. `python3 -I scripts/check_grounding.py --sources <source files> --report <draft>`: every number and link not found in the sources must be fixed, removed, or be a stated calculation from source numbers.

After any fix, read the changed paragraph again as the reader; a fix that breaks the flow is not done.

## 7. Return

Return the finished text only, and next to it a log: the recipe, the question chain per section, the read-through notes, and the final guardrail output. Do not send, publish or overwrite approved documents.
