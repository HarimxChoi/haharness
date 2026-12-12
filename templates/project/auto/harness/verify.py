"""Run the project's checks in stages, cheapest first: side by side within a stage, unchanged ones skipped, few lines printed."""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from itertools import groupby
from pathlib import Path

from common import ROOT, agent_reply, command, digest, load, patient, save

LOGS = ROOT / "runs" / "checks"
REVIEWS = ROOT / "runs" / "reviews"
SKIP = {".git", ".lake", ".venv", "node_modules", "__pycache__", ".pytest_cache", ".ruff_cache"}


def hashes(inputs: list[str]) -> dict[str, str]:
    out = {}
    for item in inputs:
        path = ROOT / item
        found = [path] if path.is_file() else []
        for folder, dirs, names in os.walk(path):
            dirs[:] = sorted(d for d in dirs if d not in SKIP)
            found += [Path(folder) / n for n in sorted(names)]
        out |= {f.relative_to(ROOT).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest() for f in found}
    return out


def fingerprint(check: dict, files: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps([check, files], sort_keys=True).encode()).hexdigest()


def last_review(name: str, verdict: str | None = None) -> dict:
    path = REVIEWS / f"{name}.jsonl"
    rows = [json.loads(r) for r in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
    return next((r for r in reversed(rows) if verdict in (None, r["verdict"])), {})


def record_review(name: str, key: str, files: dict[str, str], verdict: str, by: str, note: str, use: dict | None = None) -> None:
    REVIEWS.mkdir(parents=True, exist_ok=True)
    row = {"ts": int(time.time()), "key": key, "verdict": verdict, "by": by, "note": note, "usage": use or {}, "files": files}
    with (REVIEWS / f"{name}.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


def packet(check: dict, files: dict[str, str]) -> str:
    """Point the reviewer only at what changed since the last review that passed."""
    before = last_review(check["id"], "pass").get("files", {})
    changed = sorted(f for f in files.keys() | before.keys() if files.get(f) != before.get(f))
    more = f" and {len(changed) - 40} more under {', '.join(check['inputs'])}" if len(changed) > 40 else ""
    return (f"{check['ask']}\nRead only what you need from the files changed since the last passed review: "
            f"{', '.join(changed[:40])}{more}\nThe scripted checks passed; do not repeat them and do not edit anything.\n"
            "Reply with one line, VERDICT: pass or VERDICT: fail, then at most 8 lines, each with path:line and the problem.\n")


def review(check: dict, reviewer: str) -> tuple[str, list[str]]:
    files = hashes(check["inputs"])
    key, name = fingerprint(check, files), check["id"]
    last = last_review(name)
    if last.get("key") != key and reviewer:
        LOGS.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(command(reviewer), shell=True, cwd=ROOT, input=packet(check, files), capture_output=True,
                           text=True, encoding="utf-8", errors="replace")
        (LOGS / f"{name}.log").write_text(r.stdout + r.stderr, encoding="utf-8")
        reply, use = agent_reply(r.stdout)
        verdicts = re.findall(r"^\W*VERDICT:\s*(pass|fail)\W*$", reply, re.M | re.I)
        if len(set(v.lower() for v in verdicts)) == 1 and r.returncode == 0:
            note = "\n".join(line for line in reply.splitlines() if line.strip() and "VERDICT:" not in line)[:1500]
            record_review(name, key, files, verdicts[0].lower(), check["by"], note, use)
            last = last_review(name)
    if last.get("key") != key:
        return "needed", [f"review needed: {name} (by {check['by']})", *packet(check, files).splitlines()[:2],
                          f"then: python harness/verify.py --verdict {name}:{key[:12]} pass --by NAME --note TEXT"]
    return last["verdict"], [] if last["verdict"] == "pass" else [f"review {name} FAILED by {last['by']}", *last["note"].splitlines()[:8]]


def run_command(check: dict, key: str, cache: dict[str, str], fresh: bool) -> tuple[str, list[str]]:
    name = check["id"]
    if check.get("inputs") and cache.get(name) == key and not fresh:
        return "same", []
    log, t0 = LOGS / f"{name}.log", time.time()
    try:
        with log.open("wb") as f:
            code = subprocess.run(command(check["run"]), shell=True, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=f,
                                  stderr=subprocess.STDOUT, timeout=60 * check.get("minutes", 30)).returncode
    except subprocess.TimeoutExpired:
        code = "time limit"
    if code == 0:
        return "pass", []
    return "fail", [f"{name} FAILED (exit {code}, {time.time() - t0:.0f}s), full log {log.relative_to(ROOT).as_posix()}",
                    *digest(log.read_text(encoding="utf-8", errors="replace"))]


def run_checks(config: dict, reviews: bool, fresh: bool, use_reviewer: bool) -> int:
    LOGS.mkdir(parents=True, exist_ok=True)
    cache_file = LOGS / "cache.json"
    cache = json.loads(patient(lambda: cache_file.read_text(encoding="utf-8"))) if cache_file.exists() else {}
    ok, same, left = 0, 0, [c for c in config["checks"] if reviews or not c.get("ask")]
    reviewers = config.get("reviewers", {}) if use_reviewer else {}
    waiting: list[str] = []
    for _, group in groupby(list(left), key=lambda c: c.get("stage", 0)):
        stage = list(group)
        left = left[len(stage):]
        keys = {c["id"]: fingerprint(c, hashes(c.get("inputs", []))) for c in stage if c.get("run")}
        with ThreadPoolExecutor(config.get("limits", {}).get("checks", 4)) as pool:
            done = list(pool.map(lambda c: review(c, reviewers.get(c["by"], "")) if c.get("ask")
                                 else run_command(c, keys[c["id"]], cache, fresh), stage))
        ok += sum(state in ("pass", "same") for state, _ in done)
        same += sum(state == "same" for state, _ in done)
        passed = {c["id"]: keys[c["id"]] for c, (state, _) in zip(stage, done) if state == "pass" and c.get("run")}
        if passed:
            cache |= passed
            save(cache_file, cache)
        waiting += [line for state, lines in done if state == "needed" for line in lines]
        failed = [lines for state, lines in done if state == "fail"]
        if failed:
            print(f"verify: {ok} ok, {len(failed)} failed" + (f", {len(left)} later not run" if left else ""))
            print("\n".join(line for lines in failed for line in lines[:max(4, 13 // len(failed))]))
            return 1
    print(f"verify: {ok} ok" + (f" ({same} unchanged, not rerun)" if same else ""))
    if waiting:
        print("\n".join(waiting))
    return 3 if waiting else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--no-review", action="store_true", help="scripts only; no reviewer is called or asked for")
    ap.add_argument("--review", action="store_true", help="send open reviews to the commands in reviewers (uses tokens)")
    ap.add_argument("--fresh", action="store_true", help="rerun unchanged checks too")
    ap.add_argument("--verdict", nargs=2, metavar=("ID:KEY", "pass|fail"))
    ap.add_argument("--by", default="")
    ap.add_argument("--note", default="")
    a = ap.parse_args()
    config = load()
    if not a.verdict:
        return run_checks(config, not a.no_review, a.fresh, a.review)
    name, _, short = a.verdict[0].partition(":")
    check = next((c for c in config["checks"] if c["id"] == name and c.get("ask")), None)
    if not check or a.verdict[1] not in ("pass", "fail") or not a.by or a.by in {line["id"] for line in config["lanes"]}:
        ap.error("--verdict needs a review id:key, pass or fail, and --by naming someone who did not build the change")
    files = hashes(check["inputs"])
    key = fingerprint(check, files)
    if len(short) < 12 or not key.startswith(short):
        ap.error("the files changed after that review was requested; run verify again")
    record_review(name, key, files, a.verdict[1], a.by, a.note)
    print(f"recorded {a.verdict[1]} for {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
