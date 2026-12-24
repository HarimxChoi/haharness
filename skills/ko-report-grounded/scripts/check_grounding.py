#!/usr/bin/env python3
"""Deterministic grounding check: are a report's numbers and links present in its sources?

A number counts as grounded when the same digits (commas removed) occur in any source file.
One-digit integers are skipped (section numbers, list items). Links count as grounded when the
URL (without trailing punctuation) occurs in a source. This catches invented or altered numbers
and links; it cannot tell whether a grounded number is attached to the right claim. That part is
left to the claim-level fidelity review.

Usage: python check_grounding.py --sources SRC... --report FILE [--json]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

NUM = re.compile(r"(?<![A-Za-z0-9_./-])(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?(?![A-Za-z0-9_])")
URL = re.compile(r"https?://[^\s)\]>\"']+")


def norm_nums(text: str) -> set[str]:
    out = set()
    for m in NUM.finditer(text):
        whole = m.group(1).replace(",", "")
        out.add(whole + ("." + m.group(2) if m.group(2) else ""))
    return out


def strip_sources(text: str) -> str:
    # do not count the report's own sources section or code/paths
    text = re.split(r"(?m)^#{1,6} (?:출처|Sources)\b", text)[0]
    text = re.sub(r"`[^`]*`", "", text)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"(?m)^(#{1,6} )[\d.]+ ", r"\1", text)  # heading numbers
    text = re.sub(r"\d+(?:\.\d+)*(?=장|절)", "", text)  # cross-references such as 4.2절, 6장
    return text


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", nargs="+", type=Path, required=True)
    ap.add_argument("--report", type=Path, required=True)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    src = "\n".join(p.read_text("utf-8") for p in a.sources)
    src_nums = norm_nums(src)
    src_urls = {u.rstrip(".,;:") for u in URL.findall(src)}
    rep = a.report.read_text("utf-8")
    urls = [u.rstrip(".,;:") for u in URL.findall(rep)]
    body = URL.sub("", strip_sources(rep))
    nums = []
    for m in NUM.finditer(body):
        whole = m.group(1).replace(",", "")
        n = whole + ("." + m.group(2) if m.group(2) else "")
        if not m.group(2) and len(whole) == 1:
            continue
        if re.fullmatch(r"20[0-9]{2}", whole):  # years are checked as dates elsewhere
            pass
        nums.append(n)
    missing_nums = sorted({n for n in nums if n not in src_nums}, key=lambda x: float(x))
    missing_urls = sorted({u for u in urls if u not in src_urls})
    res = {
        "report": str(a.report),
        "numbers_total": len(nums),
        "numbers_unique": len(set(nums)),
        "numbers_not_in_sources": missing_nums,
        "number_grounding_rate": round(1 - len(missing_nums) / len(set(nums)), 3) if nums else None,
        "links_total": len(urls),
        "links_unique": len(set(urls)),
        "links_not_in_sources": missing_urls,
        "link_grounding_rate": round(1 - len(missing_urls) / len(set(urls)), 3) if urls else None,
    }
    print(json.dumps(res, ensure_ascii=False, indent=1 if a.json else None))
    return 0


if __name__ == "__main__":
    sys.exit(main())
