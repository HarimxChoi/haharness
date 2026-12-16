"""Run queued experiments and agent tasks with nobody watching: slots, time limits, retries, resume after a crash."""
import argparse
import json
import math
import os
import re
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path
from typing import IO

import agents
import devices
import harness_lint
import sweep
from common import JOBS, ROOT, RUNS, agent_reply, command, execute, held, hold, load, log_digest, read, rows, save

STOP = RUNS / "STOP"
MANIFEST = RUNS / "manifest.jsonl"
ENDED: dict[Path, dict] = {}  # an attempt that ended never changes, so it is read once


# ---------- files and locks ----------
def result_rows(job: dict) -> list[dict]:
    """Numbers a job wrote to result.json, one dict or a list, joined with the parameters of that run."""
    path = JOBS / job["id"] / "result.json"
    if not path.exists():
        return []
    data = read(path)
    found, params = data if isinstance(data, list) else [data], job["params"]
    if not all(isinstance(r, dict) for r in found) or (len(params) > 1 and len(found) != len(params)):
        raise ValueError(f"result.json needs one object per config ({len(params) or 1})")
    return [{**(params[i] if i < len(params) else {}), **r} for i, r in enumerate(found)]


def expects_problems(job: dict) -> list[str]:
    """Shape of the optional "expects": {"metric": name or [names], "rows": count, "denominator": field}."""
    want = job["expects"]
    metric = want.get("metric") if isinstance(want, dict) else None
    names = metric if isinstance(metric, list) else [metric]
    if not isinstance(want, dict) or not set(want) <= {"metric", "rows", "denominator"} or not names or not all(isinstance(n, str) and n for n in names):
        return ['expects is {"metric": name or [names], "rows": count, "denominator": field}; only metric is required']
    out = ["expects checks result.json, so the job needs run"] * (not job.get("run"))
    if "rows" in want and not (isinstance(want["rows"], int) and not isinstance(want["rows"], bool) and want["rows"] > 0):
        out.append("expects.rows must be a whole number above 0")
    if "denominator" in want and not (isinstance(want["denominator"], str) and want["denominator"]):
        out.append("expects.denominator must be a field name")
    return out


def expectation(job: dict) -> str:
    """Why result.json does not meet the job's "expects", or nothing."""
    want, path = job["expects"], JOBS / job["id"] / "result.json"
    if not path.exists():
        return "result check failed: result.json is missing"
    found = result_rows(job)
    if not found:
        return "result check failed: result.json has no rows"
    for name in want["metric"] if isinstance(want["metric"], list) else [want["metric"]]:
        for i, r in enumerate(found):
            v = r.get(name)
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                return f"result check failed: row {i} has no finite {name}"
    if "rows" in want and len(found) != want["rows"]:
        return f"result check failed: {len(found)} rows, expected {want['rows']}"
    for i, r in enumerate(found if "denominator" in want else []):
        v = r.get(want["denominator"])
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v == 0:
            return f"result check failed: row {i} has {want['denominator']} {'missing' if v is None else 'of ' + str(v)}"
    return ""


# ---------- state, always derived from the job folders ----------
def load_jobs() -> dict[str, dict]:
    jobs = [read(p) for p in JOBS.glob("*/job.json")]
    return {j["id"]: j for j in sorted(jobs, key=lambda j: j["order"])}


def attempts(job_id: str) -> list[dict]:
    paths = sorted((JOBS / job_id).glob("a*.json"), key=lambda p: int(p.stem[1:]))
    found = {p: ENDED.get(p) or read(p) for p in paths}
    ENDED.update({p: a for p, a in found.items() if "end" in a})
    return list(found.values())


def own_state(job: dict) -> str:
    tries = attempts(job["id"])
    if tries and "end" not in tries[-1]:
        if held(JOBS / job["id"] / "lock"):
            return "running"
        tries = attempts(job["id"])
    return settled(job, tries)


def settled(job: dict, tries: list[dict]) -> str:
    if tries and tries[-1].get("ok"):
        return "done"
    return "failed" if agents.failures(tries) > job["retries"] else "waiting"


def states(jobs: dict[str, dict]) -> dict[str, str]:
    out: dict[str, str] = {}
    for name, job in jobs.items():  # needs always point to earlier jobs
        state = own_state(job)
        stuck = state == "waiting" and any(out.get(n, "failed") in ("failed", "blocked") for n in job["needs"])
        out[name] = "blocked" if stuck else state
    return out


# ---------- adding work ----------
def work(job: dict) -> tuple:
    """What a command job computes; packed jobs name their own folder, which does not make them different."""
    return job["run"].replace(f"runs/jobs/{job['id']}/", "") if job.get("run") else None, job["params"]


def agent_problems(job: dict, config: dict) -> list[str]:
    """What an agent task needs from harness.json and git; asked again when it starts, because both can change meanwhile."""
    lane = next((one for one in config["lanes"] if one["id"] == job.get("lane")), None)
    out = [] if lane or job.get("plans") else [f"lane '{job.get('lane')}' is not in harness.json"]
    asked = [agents.choose(job, lane, n) for n in range(8)]
    out += [f"agent '{a}' is not in agents in harness.json" for a in dict.fromkeys(asked) if not config.get("agents", {}).get(a)]
    if job.get("plans") and not isinstance(config.get("plan_runs"), list):
        out.append("a planning task needs plan_runs in harness.json: the starts of the commands a plan may use, or [] for agent tasks only")
    if not agents.has_commit() or agents.git(ROOT, "rev-parse", "--show-prefix").strip():
        out.append("agent tasks need this folder to be a git repository of its own with a commit, because each works in a copy")
    return out


def job_problems(job: dict, jobs: dict[str, dict], config: dict) -> list[str]:
    name, out = str(job.get("id")), []
    if not re.fullmatch(r"[A-Za-z0-9][\w.-]{0,80}", name) or name.casefold() in {j.casefold() for j in jobs}:
        out.append("needs a new id made of letters, digits, . _ -")
    if sum(bool(job.get(k)) for k in ("run", "task", "pick")) != 1:
        out.append("give either run (a command) or task (text for an agent)")
    out += agent_problems(job, config) if job.get("task") else []
    if not (isinstance(job.get("hours"), (int, float)) and job["hours"] > 0):
        out.append("needs hours, the time limit")
    if not (isinstance(job.get("retries", 1), int) and job.get("retries", 1) >= 0):
        out.append("retries must be 0 or more")
    have = config.get("resources", {})
    if job.get("gpus", 0) > len(have.get("gpus", [])):
        out.append(f"asks for {job['gpus']} GPUs; resources.gpus in harness.json lists {len(have.get('gpus', []))}")
    if "cpu_only" in job and not isinstance(job["cpu_only"], bool):
        out.append("cpu_only is true or false")
    if job.get("cpu_only") and (job.get("gpus") or job.get("gpu_gb") is not None):
        out.append("cpu_only cannot be combined with gpus or gpu_gb")
    if "expects" in job:
        out += expects_problems(job)
    if job.get("gpu_gb") is not None and not job.get("gpus"):
        out.append("gpu_gb needs gpus")
    if not (job.get("gpu_gb") in (None, "auto") or (isinstance(job["gpu_gb"], (int, float)) and job["gpu_gb"] > 0)):
        out.append("gpu_gb is a number of GB per GPU, or auto")
    if job.get("cpus", 1) > (have.get("cpus") or os.cpu_count() or 1):
        out.append("asks for more CPU cores than there are")
    out += [f"slot '{r}' is not in resources.slots or too small" for r, n in job.get("uses", {}).items() if n > have.get("slots", {}).get(r, 0)]
    out += [f"{k} unknown job '{n}'" for k in ("needs", "after") for n in job.get(k, []) if n not in jobs]
    return [f"{name}: {p}" for p in out]


def add(wanted: list[dict]) -> list[str]:
    """Add all rows or none; a sweep leaves out values that are already queued or done."""
    while not (lock := hold(RUNS / "add.lock")):
        time.sleep(0.1)
    try:
        return add_locked(wanted)
    finally:
        lock.close()


def add_locked(wanted: list[dict]) -> list[str]:
    config, jobs, ready, known = load(), load_jobs(), [], []
    out = harness_lint.problems(config) if any(row.get("task") for row in wanted) else []
    order = max((j["order"] for j in jobs.values()), default=0)
    for row in wanted:
        bad = sweep.problems(row)
        out += [f"{row.get('id')}: {p}" for p in bad]
        made, same = [] if bad else sweep.expand(row), []
        for job in made:
            twin = next((j["id"] for j in jobs.values() if job.get("run") and work(j) == work(job)), None)
            if twin and not job.get("again"):
                same.append(f"{job['id']}: same command as {twin}; set \"again\": true to repeat it")
                continue
            links = {k: [m for n in job.get(k, []) for m in ([n] if n in jobs else [j for j in jobs if jobs[j]["group"] == n] or [n])]
                     for k in ("needs", "after")}  # a sweep's name stands for all its jobs
            job = {"retries": 1, **job, **links, "order": (order := order + 1)}
            out += job_problems(job, jobs, config)
            ready.append(job)
            jobs[str(job["id"])] = job
        out, known = (out + same, known) if len(same) == len(made) else (out, known + same)
    if not out:
        print(*(f"left out {text}" for text in known), sep="\n", end="\n" * bool(known))
        for job in ready:
            (JOBS / job["id"]).mkdir(parents=True)
            save(JOBS / job["id"] / "params.json", job["params"])
            save(JOBS / job["id"] / "job.json", job)
    return out


# ---------- one attempt, in its own process ----------
def run_command(job: dict, row: dict, log: IO, lock: IO, env: dict[str, str]) -> str:
    """Run an experiment; returns why it failed, or nothing."""
    (JOBS / job["id"] / "result.json").unlink(missing_ok=True)
    meter = devices.Meter(row["gpus"]) if row["gpus"] and row["gb"] is None else None
    if meter:
        meter.start()
    row["exit"] = execute(job["run"], log, job["hours"], env=env, lock=lock)
    row |= meter.finish() if meter else {}
    if row["exit"] != 0:
        return "time limit" if row["exit"] == "time limit" else f"exit {row['exit']}"
    try:
        result_rows(job)
    except ValueError as e:
        return f"unreadable result: {e}"
    if "expects" in job and (why := expectation(job)):
        return why
    gate = job.get("done_when")
    code = execute(gate, log, 1, env=env, lock=lock) if gate else 0
    return "" if code == 0 else f"finished, but its check failed (exit {code})"


def run_agent(job: dict, tries: list[dict], row: dict, log: IO, lock: IO, env: dict[str, str]) -> str:
    """Let an agent work in its own copy, check the copy, then merge it; returns why it failed, or nothing."""
    config, folder, n = load(), JOBS / job["id"], row["attempt"]
    if bad := harness_lint.problems(config) + agent_problems(job, config):
        return "not started: " + "; ".join(bad[:4])
    lane = next((one for one in config["lanes"] if one["id"] == job.get("lane")), None)
    shares, gate, log_path = config.get("share", []), job.get("done_when", agents.GATE), folder / f"a{n}.log"
    tree, row["base"], kept = agents.open_copy(job, n, tries, config)
    try:
        env = {**env, "PROJECT_ROOT": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1"}
        shown = f"The queue now:\n{status()}\n" if job.get("plans") else ""  # a planner must see what failed, not only the scores
        if job.get("show"):
            r = subprocess.run(command(job["show"]), shell=True, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
            shown += f"Output of `{job['show']}`:\n{r.stdout[-3000:]}"
        note = folder / f"a{n}.brief.md"
        note.write_text(agents.brief(job, lane, config, tries, kept, shown), encoding="utf-8")
        row["exit"] = execute(config["agents"][row["agent"]], log, job["hours"], tree, env, note, lock)
        reply, row["usage"], trouble = agent_reply(log_path.read_text(encoding="utf-8", errors="replace"))
        (folder / "reply.md").write_text(reply[-20000:], encoding="utf-8")
        row["result"], row["files"], stray = agents.collect(tree, row["base"], lane, shares)
        (folder / f"a{n}.patch").write_text(agents.git(ROOT, "diff", "--binary", row["base"], row["result"]), encoding="utf-8")
        if trouble and row["exit"] != 0:
            row["outage"] = " ".join(trouble.split())[:200]
            return f"its service failed: {row['outage']}"
        said = " ".join(reply.split())
        if stray:
            return f"changed files outside its lane: {', '.join(stray[:8])}"
        if row["exit"] != 0:
            return "time limit" if row["exit"] == "time limit" else f"exit {row['exit']}; it said: {said[-200:]}"
        if job.get("plans"):
            plan, why = agents.planned(reply)
            limit = agents.plan_limit(config)
            size = [j for r in plan if not sweep.problems(r) for j in sweep.expand(r)]
            bad = [why] if why else [f"{len(size)} jobs planned; limits.plan_jobs is {limit}"] if len(size) > limit \
                else agents.outside(size, config["plan_runs"]) or add(plan)
            return "plan refused: " + "; ".join(bad[:6]) if bad else ""
        if not row["files"] and not job.get("done_when"):  # the project's own checks passed before, so they prove nothing here
            return f"changed nothing; it said: {said[:200]}"
        code = execute(gate, log, 1, tree, env, lock=lock)
        if code != 0:
            return f"finished, but its check failed (exit {code})" + ("" if row["files"] else f"; it changed nothing and said: {said[:200]}")
        if job.get("candidate"):
            mark = log_path.stat().st_size
            code = execute(job["score"], log, 1, tree, env, lock=lock)
            found = re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", log_path.read_bytes()[mark:].decode("utf-8", "replace"))
            if code != 0 or not found:
                return "its score command gave no number"
            row["score"] = float(found[-1])
            return ""
        return agents.merge(row["files"], row["base"], row["result"], tree, lambda: execute(gate, log, 1, tree, env, lock=lock) == 0)
    finally:
        agents.close_copy(tree, shares)


def pick_best(job: dict, row: dict, log: IO, lock: IO, env: dict[str, str]) -> str:
    """Merge the best passing candidate; if it no longer fits the project, try the next one."""
    done = [(c, tries[-1]) for c in job["pick"] if (tries := attempts(c)) and tries[-1].get("ok")]
    why, config, gate = "no candidate passed its check", load(), job.get("done_when", agents.GATE)
    for name, last in sorted(done, key=lambda x: x[1]["score"], reverse=job["better"] == "high"):
        tree, _, _ = agents.open_copy(job, row["attempt"], [last], config)
        try:
            why = agents.merge(last["files"], last["base"], last["result"], tree, lambda: execute(gate, log, 1, tree, env, lock=lock) == 0)
        finally:
            agents.close_copy(tree, config.get("share", []))
        log.write(f"{name} score {last['score']}: {why or 'merged'}\n".encode())
        if not why:
            row["picked"], row["score"] = name, last["score"]
            break
    return why


def attempt(job_id: str, place: dict) -> int:
    folder = JOBS / job_id
    for _ in range(30):
        lock = hold(folder / "lock")
        if lock:
            break
        time.sleep(0.1)
    else:
        return 1
    job, tries = read(folder / "job.json"), attempts(job_id)
    if settled(job, tries) != "waiting":
        return 1
    n, start, config = len(tries) + 1, time.time(), load()
    row = {"attempt": n, "start": start, "exit": 0, **place}
    if job.get("task"):
        row["agent"] = agents.choose(job, next((one for one in config["lanes"] if one["id"] == job.get("lane")), None), agents.failures(tries))
    env = {**os.environ, "JOB_ID": job_id, "JOB_DIR": str(folder), "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8",
           **devices.environment(job, place, config)}
    save(folder / f"a{n}.json", row)
    log_path = folder / f"a{n}.log"
    with log_path.open("wb", buffering=0) as log:  # commands write to the same file
        try:
            why = run_command(job, row, log, lock, env) if job.get("run") else pick_best(job, row, log, lock, env) if job.get("pick") \
                else run_agent(job, tries, row, log, lock, env)
        except Exception as e:  # whatever went wrong, the next attempt and the user need to see it
            why = f"harness error: {type(e).__name__}: {e}"
        if why:
            log.write(f"\nrefused: {why}\n".encode())
    if why and place["gpus"]:
        row["oom"] = bool(devices.OOM.search(log_path.read_text(encoding="utf-8", errors="replace")))
    end = time.time()
    save(folder / f"a{n}.json", {**row, "end": end, "seconds": round(end - start, 1), "ok": not why, "why": why})
    return 0


# ---------- the loop ----------
def record(jobs: dict[str, dict]) -> None:
    """One manifest row per finished or lost attempt; only the runner writes this file."""
    seen = {r.get("run_id") for r in rows(MANIFEST)}
    for name, job in jobs.items():
        for a in attempts(name):
            run_id = f"{name}/a{a['attempt']}"
            if run_id in seen:
                continue
            if "end" not in a:
                if held(JOBS / name / "lock"):
                    continue
                a = attempts(name)[a["attempt"] - 1]
                if "end" not in a:
                    a |= {"end": time.time(), "ok": False, "exit": None, "why": "lost: the machine or its process stopped"}
                    save(JOBS / name / f"a{a['attempt']}.json", a)
                    agents.close_copy(agents.TREES / f"{name}-a{a['attempt']}", load().get("share", []))
            row = {"run_id": run_id, "ok": a["ok"], "exit": a["exit"], "why": a["why"], "start": round(a["start"], 2),
                   "seconds": a.get("seconds"), "group": job["group"],
                   "run": job.get("run") or (f"agent: {job['task'][:200]}" if job.get("task") else f"best of {len(job['pick'])}"),
                   "gpus": a.get("gpus", []), "shared": a.get("gb") is not None, "usage": a.get("usage", {}),
                   **{k: a[k] for k in ("code", "agent", "score", "picked", "files", "outage") if k in a},
                   "results": result_rows(job) if a["ok"] else []}
            with MANIFEST.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")


def picture(jobs: dict[str, dict], now: dict[str, str]) -> tuple[dict[str, list[dict]], dict[str, list[str]], dict[str, dict]]:
    """Attempts of every job, jobs by group, and what the running jobs occupy."""
    tries = {n: attempts(n) for n in jobs}
    groups: dict[str, list[str]] = {}
    for n, j in jobs.items():
        groups.setdefault(j["group"], []).append(n)
    return tries, groups, {n: {"gpus": tries[n][-1]["gpus"], "gb": tries[n][-1]["gb"]} for n in jobs if now[n] == "running"}


def run(hours: float | None, poll: float) -> int:
    lock = hold(RUNS / "runner.lock")
    if not lock:
        print("another runner is already working on this queue")
        return 1
    began, children, config = time.time(), {}, load()
    while True:
        with suppress(ValueError):  # harness.json is being edited; keep the last good one
            config = load()
        jobs, resting = load_jobs(), False
        record(jobs)
        now = states(jobs)
        tries, groups, placed = picture(jobs, now)
        for name, (child, spot) in children.items():
            if child.poll() is None and name not in placed:
                placed[name] = {**spot, "new": len(tries[name]) == spot["tries"]}
        if not STOP.exists() and not (hours and time.time() - began > hours * 3600):
            gpus = devices.gpu_info() if config.get("resources", {}).get("gpus") else {}
            version = None
            for name, job in jobs.items():
                if name in placed or now[name] != "waiting" or any(now[n] != "done" for n in job["needs"]) \
                        or any(now[n] in ("waiting", "running") for n in job["after"]):
                    continue
                spot, reason = devices.place(job, placed, jobs, tries, groups, config, gpus, began)
                resting = resting or devices.LATER in reason
                if spot:
                    version = agents.code_version() if version is None else version
                    spot["code"] = version
                    flags = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
                    child = subprocess.Popen([sys.executable, "-B", str(Path(__file__).resolve()), "_attempt", name, json.dumps(spot)],
                                             cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                             stderr=subprocess.DEVNULL, **flags)
                    children[name] = child, {**spot, "tries": len(tries[name])}
                    placed[name] = {**spot, "new": True}
        if not placed and not resting:
            break
        time.sleep(poll)
    record(load_jobs())
    lock.close()
    print(status())
    return 0 if all(s == "done" for s in states(load_jobs()).values()) else 1


# ---------- short reports ----------
def status(most: int = 12) -> str:
    jobs, config = load_jobs(), load()
    now = states(jobs)
    tries, groups, placed = picture(jobs, now)
    gpus = devices.gpu_info() if config.get("resources", {}).get("gpus") else {}
    count = {s: sum(v == s for v in now.values()) for s in ("done", "running", "waiting", "failed", "blocked")}
    used, limit = devices.agent_runs(tries), config.get("limits", {}).get("agent_runs", 0)
    head = ", ".join(f"{n} {s}" for s, n in count.items() if n or s == "done") + f" | agent runs {used}/{limit}" \
        + f" | runner {'on' if held(RUNS / 'runner.lock') else 'off'}" + (" | STOP is set: delete runs/STOP to go on" if STOP.exists() else "")
    lines = []
    for state in ("failed", "running", "blocked", "waiting"):
        for group, names in groups.items():
            names = [n for n in names if now[n] == state]
            for name in names if state in ("failed", "running") else names[:1]:
                job, text = jobs[name], ""
                if state == "failed":
                    last = log_digest(JOBS / name / f"a{len(tries[name])}.log", 4, agent=bool(job.get("task")))
                    text = f"{tries[name][-1].get('why', 'lost')} after {len(tries[name])} tries{': ' + last[-1][:140] if last else ''}"
                    patch = f"runs/jobs/{name}/a{len(tries[name])}.patch"
                    text += f"; {tries[name][-1]['agent']}, diff in {patch}" if (ROOT / patch).exists() and (ROOT / patch).stat().st_size else ""
                elif state == "running":
                    spot = placed[name]
                    text = f"{(time.time() - tries[name][-1]['start']) / 3600:.1f}h of {job['hours']}h"
                    text += f", GPU {','.join(map(str, spot['gpus']))}" if spot["gpus"] else ""
                    text += f" sharing {spot['gb']} GB" if spot["gb"] else ""
                elif state == "blocked":
                    text = "needs " + ", ".join(n for n in job["needs"] if now.get(n) in ("failed", "blocked"))
                elif all(now[n] == "done" for n in job["needs"]) and not any(now[n] in ("waiting", "running") for n in job["after"]):
                    text = devices.place(job, placed, jobs, tries, groups, config, gpus)[1]
                else:
                    text = "after " + ", ".join([n for n in job["needs"] + job["after"] if now[n] in ("waiting", "running")][:3])
                lines.append([state, name, len(names) if state in ("blocked", "waiting") else 1, group, text])
    merged: list[list] = []
    for row in lines:  # the same failure across a sweep is one line
        same = next((m for m in merged if row[0] == "failed" and (m[0], m[3], m[4]) == (row[0], row[3], row[4])), None)
        if same:
            same[2] += 1
        else:
            merged.append(row)
    lines = [f"{s:8}{n}{f' and {k - 1} more of {g}' if k > 1 else ''}  {t}".rstrip() for s, n, k, g, t in merged]
    hints = [h for names in groups.values() if (h := devices.hint([jobs[n] for n in names], tries, gpus)) and any(now[n] == "waiting" for n in names)]
    return "\n".join([head, *lines[:most], *([f"+{len(lines) - most} more"] if len(lines) > most else []), *(f"hint: {h}" for h in hints[:2])])


def results(key: str, top: int, high: bool) -> str:
    every = [{**r, "run_id": m["run_id"]} for m in rows(MANIFEST) for r in m.get("results", [])]
    found = sorted((r for r in every if isinstance(r.get(key), (int, float)) and r[key] == r[key]), key=lambda r: r[key], reverse=high)
    if not found:
        seen = sorted({k for r in every for k, v in r.items() if isinstance(v, (int, float))})
        return f"no finished run reported '{key}'; " + (f"reported: {', '.join(seen)}" if seen else "a job reports by writing JSON such as {\"loss\": 0.1} to result.json in its JOB_DIR")
    out = [f"{r['run_id']}  " + "  ".join(f"{k}={v:.6g}" if isinstance(v, float) else f"{k}={v}" for k, v in r.items() if k != "run_id")[:200]
           for r in found[:top]]
    return "\n".join([f"{len(found)} results by {key}; the best of many is partly luck, so rerun the top ones with new seeds", *out])


def team() -> str:
    """What each agent delivered and cost, so the cheapest one that does the job can be chosen per lane."""
    jobs, total = load_jobs(), {}
    for row in rows(MANIFEST):
        if row.get("agent") and "outage" not in row:
            job = jobs.get(row["run_id"].rsplit("/", 1)[0], {})
            key = row["agent"], "plan" if job.get("plans") else job.get("lane", "?")
            t = total.setdefault(key, {"runs": 0, "ok": 0, "s": 0.0, "in": 0, "out": 0, "usd": 0.0})
            use = row.get("usage", {})
            t["runs"], t["ok"], t["s"] = t["runs"] + 1, t["ok"] + row["ok"], t["s"] + (row["seconds"] or 0)
            t["in"] += sum(use.get(k, 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
            t["out"], t["usd"] = t["out"] + use.get("output_tokens", 0), t["usd"] + use.get("usd", 0)
    out = []
    for (agent, lane), t in sorted(total.items()):
        n = max(t["ok"], 1)  # failed tries count toward the cost of the ones that passed
        out.append(f"{agent} in {lane}: {t['ok']}/{t['runs']} passed, {'per pass' if t['ok'] else 'in total'} {t['s'] / n / 60:.1f} min, "
                   f"{t['in'] // n} in and {t['out'] // n} out tokens" + (f", ${t['usd'] / n:.2f}" if t["usd"] else ""))
    return "\n".join(out) or "no agent has run yet"


def wait(poll: float) -> int:
    """Return only when a job newly failed or nothing is left to do, so an agent can sleep at no cost."""
    first = {n for n, s in states(load_jobs()).items() if s == "failed"}
    while True:
        now = states(load_jobs())
        idle = not held(RUNS / "runner.lock")
        if idle or {n for n, s in now.items() if s == "failed"} - first:
            print(status())
            return 0
        time.sleep(poll)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="do", required=True)
    p = sub.add_parser("add", help="add jobs from a JSONL file or - for stdin; all or none")
    p.add_argument("file")
    p = sub.add_parser("run", help="work through the queue, then print the status")
    p.add_argument("--hours", type=float, help="start no new jobs after this long")
    p.add_argument("--poll", type=float, default=5)
    sub.add_parser("wait", help="sleep until a job fails or the queue ends").add_argument("--poll", type=float, default=20)
    sub.add_parser("status")
    sub.add_parser("team", help="pass rate, time and tokens per agent and lane")
    p = sub.add_parser("results", help="rank result.json files written by jobs to $JOB_DIR")
    p.add_argument("key")
    p.add_argument("--top", type=int, default=10)
    p.add_argument("--high", action="store_true", help="higher is better")
    sub.add_parser("retry", help="allow a failed job one more try").add_argument("id")
    p = sub.add_parser("_attempt")
    p.add_argument("id")
    p.add_argument("place", type=json.loads)
    a = ap.parse_args()
    if a.do == "add":
        text = sys.stdin.read() if a.file == "-" else Path(a.file).read_text(encoding="utf-8")
        found = add([json.loads(line) for line in text.splitlines() if line.strip()])
        print("\n".join(f"- {p}" for p in found) or status())
        return 1 if found else 0
    if a.do == "run":
        return run(a.hours, a.poll)
    if a.do == "wait":
        return wait(a.poll)
    if a.do == "_attempt":
        return attempt(a.id, a.place)
    if a.do == "retry":
        path = JOBS / a.id / "job.json"
        save(path, {**read(path), "retries": len(attempts(a.id))})
    print(results(a.key, a.top, a.high) if a.do == "results" else team() if a.do == "team" else status())
    return 0


if __name__ == "__main__":
    sys.exit(main())
