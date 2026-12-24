#!/usr/bin/env python3
"""Roll writing recipes: one level per factor, balanced across K recipes.

Usage: python3 -I roll_recipe.py --seed 20261207 --n 6 [--json]
Each factor's levels are spread as evenly as K allows, then shuffled independently,
so K recipes differ on many factors at once. A recipe changes how a text is written,
never what it claims.
"""

from __future__ import annotations

import argparse
import json
import random

FACTORS: dict[str, dict[str, str]] = {
    "opening": {
        "frame": "Open each section by saying, in one plain sentence, what this step does in the product.",
        "case": "Open each section with one concrete case from the sources (a page, an item, an error, a number) and let the general point come out of it.",
        "tension": "Open each section with the difficulty or the question this step has to settle, then move toward the plan.",
        "decision": "Open each section with what we plan to do, then use the rest of it to earn that choice.",
    },
    "reader": {
        "pm": "Write to the PM, who decides scope and budget and what to ask the client; knows the product, not the literature.",
        "engineer": "Write to the engineer who will build this next; wants to know what to build first and what could go wrong.",
        "builder": "Write to a colleague who built the current system; reads to see how it is treated and what is new.",
    },
    "thread": {
        "none": "No running example.",
        "running_item": "Follow one concrete item from the sources through the section (one record, one request, one error), and come back to it when the point changes.",
    },
    "evidence": {
        "gist": "In prose, say what a finding means; use at most one number in a sentence, and only when it carries the point.",
        "numbers": "Let the decisive numbers stand in the sentence that makes the claim, with their condition next to them.",
    },
    "rhythm": {
        "even": "Mostly medium sentences joined by natural connectives.",
        "varied": "Mix lengths: when a point lands, give it a short plain sentence after a longer one; never more than two long sentences in a row.",
    },
    "presence": {
        "thinking_aloud": "Let the reader follow the author's thinking and situation: what we saw in the material, what we weighed, what worried us, why we settled here, in the team's voice ('우리는 …'). Only situations and reasoning the sources support.",
        "we": "Write as the team where an actor matters ('우리는 … 하려 합니다'), without narrating the reasoning process.",
        "design_doc": "Impersonal design-document voice; name actors by role (작성자, 검토자, 담당자).",
    },
    "paragraphs": {
        "short": "Short paragraphs of two or three sentences, each answering one question.",
        "long": "Longer paragraphs of four to six sentences that follow one line of reasoning to its end.",
    },
    "drafting": {
        "from_notes": "After reading, close the sources and write the first draft from your contract notes and question chain only, in Korean as you would explain it aloud; then reopen the sources and check every fact.",
        "beside_source": "Write the first draft with the sources open, section by section.",
    },
}


def roll(seed: int, n: int) -> list[dict[str, str]]:
    rng = random.Random(seed)
    columns = {}
    for f, levels in FACTORS.items():
        names = list(levels)
        col = (names * (n // len(names) + 1))[:n]
        rng.shuffle(col)
        columns[f] = col
    return [{f: columns[f][i] for f in FACTORS} for i in range(n)]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--n", type=int, default=3)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    recipes = roll(a.seed, a.n)
    if a.json:
        print(json.dumps(recipes, indent=1))
        return
    for i, r in enumerate(recipes, 1):
        print(f"## Recipe {i}")
        for f, lv in r.items():
            print(f"- {f} = {lv}: {FACTORS[f][lv]}")
        print()


if __name__ == "__main__":
    main()
