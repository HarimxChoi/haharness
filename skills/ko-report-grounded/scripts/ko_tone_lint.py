#!/usr/bin/env python3
"""Deterministic Korean tone lint for reports.

Two pattern families, kept separate so neither skill's list is privileged in evaluation:
  a: grounded-writing section 6, plus the user's own hard rules when lint.json exists in
     ~/.haharness/writing/ko-report-grounded/ ({"a_hard": {"name": "regex"}}; same names replace)
  b: im-not-ai quick-rules pattern IDs (epoko77-ai/im-not-ai, MIT)

Counts are raw; rates are per 1,000 non-space characters of body text (code, tables' pipes,
URLs and the sources section are excluded from the denominator and from matching).

Usage: python ko_tone_lint.py [--family a|b|all] [--json] FILE...
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

# ---- family a: grounded-writing + personal rules ---------------------------------------------
# hard = must be 0; soft = information only.
A_HARD = {
    "internal_process_ref": r"AGENTS\.md|CLAUDE\.md|규칙 ?\d+|영문 ?§|§ ?\d",
}
A_SOFT = {
    "su_itseumnida": r"(?:할|될|볼|줄|쓸|잴|낼) 수 있습니다",
    "reul_tonghae": r"[을를] 통해|[을를] 통하여",
    "e_isseoseo": r"에 있어서?",
    "empty_intensifier": r"다양한|핵심적인?|효과적으로|체계적으로|획기적|혁신적|원활한?|극대화|강력한|폭넓은|중요한 역할",
    "default_bridge": r"뿐만 아니라|이를 통해|이를 바탕으로|나아가|아울러|더불어",
    "closing_recap": r"결론적으로|요약하자면|종합하면|정리하자면",
    "stacked_hedge": r"수 있으며[^.\n]{0,40}(?:보입니다|예상됩니다)|것으로 보일 수|일 수도 있을",
    "noun_stack": r"(?:구축|고도화|추진|강화|활성화|최적화) 및 (?:구축|고도화|추진|강화|활성화|최적화)",
}

# ---- family b: im-not-ai quick-rules (MIT, epoko77-ai/im-not-ai v2.4.8) pattern IDs ----------
# Only patterns that a regex can count without parsing; density thresholds are left to the reader.
B_PATTERNS = {
    "A-1_e_daehae": r"에 대해서?|에 대한",
    "A-3_e_isseo": r"에 있어서?",
    "A-8_double_passive": r"되어지|되어진|지게 된다|여겨지|보여지",
    "A-9_e_uihae": r"에 의해|에 의한",
    "A-15_abstract_verb": r"보여줍니다|보여준다|제공합니다|제공한다|가져옵니다|가져온다",
    "A-19_double_particle": r"에서의|으로의|에로의|에의|으로부터의",
    "A-21_beyond": r"를 넘어|을 넘어",
    "C-8_contrast": r"아니라|것은 아닙니다|것은 아니다",
    "C-11_comma_after_ending": r"[가-힣](?:고|며|지만|면서|아서|어서),",
    "D-1_closing_lexicon": r"결론적으로|따라서|이를 통해|그러므로|요약하면|정리하자면",
    "D-2_significance": r"시사하는 바|주목할 만|매우 중요|중요한 의미",
    "D-3_enum_intro": r"다음과 같|아래와 같|크게 [두세네] 가지",
    "D-6_closing_formula": r"할 때입니다|시점입니다|할 순간",
    "D-8_cleft": r"(?:필요한|중요한) 것은|핵심은|관건은",
    "D-9_lead_to": r"로 이어집니다|로 이어진다|에 직결",
    "G-2_double_hedge": r"가능성이 있을 수|보여질 수|일 수도 있을 수",
    "I-2_formal_noun": r"주목할 점은|라는 점에 있",
    "I-3_neunde_geosida": r"다는 것입니다|다는 것이다|다는 뜻입니다|다는 뜻이다",
    "J-1_bold": r"\*\*[^*\n]{1,40}\*\*",
    "J-3_em_dash": r"—",
    "C-5_emoji": "[\U0001f300-\U0001faff\u2600-\u27bf]",
}

PERSONAL = Path.home() / ".haharness" / "writing" / "ko-report-grounded" / "lint.json"

SENT_END = re.compile(r"([가-힣]{2,6})(?:\.|\)\.)(?=\s|$)")


def body_text(text: str) -> str:
    """Drop code fences, URLs, image lines and everything from the sources heading on."""
    out, fence = [], False
    for ln in text.splitlines():
        if ln.startswith("```"):
            fence = not fence
            continue
        if fence or ln.startswith("![") or re.match(r"^#{1,6} (출처|Sources|표기)", ln):
            if re.match(r"^#{1,6} (출처|Sources)", ln):
                break
            continue
        out.append(re.sub(r"https?://\S+", "", ln))
    return "\n".join(out)


def profile(path: Path, families: set[str]) -> dict:
    raw = path.read_text("utf-8")
    body = body_text(raw)
    chars = len(re.sub(r"[\s|]", "", body))
    per_k = 1000 / chars if chars else 0.0
    res: dict = {"file": str(path), "chars_nospace": chars}
    if "a" in families:
        res["a_hard"] = {k: len(re.findall(p, body)) for k, p in A_HARD.items()}
        res["a_soft"] = {k: len(re.findall(p, body)) for k, p in A_SOFT.items()}
        res["a_soft_per_1k"] = round(sum(res["a_soft"].values()) * per_k, 3)
        bold_bullets = len(re.findall(r"(?m)^\s*[-*] \*\*[^*]+\*\*\s*[:：]", body))
        res["a_soft"]["bold_label_bullet"] = bold_bullets
    if "b" in families:
        res["b"] = {k: len(re.findall(p, body, flags=re.M)) for k, p in B_PATTERNS.items()}
        res["b_per_1k"] = round(sum(res["b"].values()) * per_k, 3)
        res["b_per_1k_excl_C11"] = round((sum(res["b"].values()) - res["b"]["C-11_comma_after_ending"]) * per_k, 3)
    # sentence-level shape, shared by both families
    prose = "\n".join(ln for ln in body.splitlines() if not ln.lstrip().startswith("|"))
    ends = [m.group(1)[-4:] for m in SENT_END.finditer(prose)]
    sents = [s for s in re.split(r"(?<=[다요])\.\s", prose) if len(s.strip()) > 5]
    if ends:
        top, n = Counter(ends).most_common(1)[0]
        res["top_ending"] = {"ending": top, "share": round(n / len(ends), 3), "sentences": len(ends)}
    if sents:
        lens = [len(re.sub(r"\s", "", s)) for s in sents]
        res["mean_sentence_chars"] = round(sum(lens) / len(lens), 1)
        res["long_sentences_gt120"] = sum(x > 120 for x in lens)
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--family", choices=["a", "b", "all"], default="all")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--personal", type=Path, default=PERSONAL, help="JSON file with extra hard rules")
    ap.add_argument("files", nargs="+", type=Path)
    a = ap.parse_args()
    if a.personal.is_file():
        A_HARD.update(json.loads(a.personal.read_text("utf-8")).get("a_hard", {}))
    fams = {"a", "b"} if a.family == "all" else {a.family}
    results = [profile(f, fams) for f in a.files]
    if a.json:
        print(json.dumps(results, ensure_ascii=False, indent=1))
    else:
        for r in results:
            print(json.dumps(r, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
