"""Decide where a job may run: whole GPU, shared GPU by memory, several GPUs, or CPU cores."""
import os
import re
import shutil
import subprocess
import threading

from agents import choose

BREAK = 3
OOM = re.compile(r"out of memory|OutOfMemoryError|CUDA_ERROR_OUT_OF_MEMORY|RESOURCE_EXHAUSTED", re.I)
THREADS = ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMEXPR_NUM_THREADS")


def gpu_info() -> dict[int, dict[str, float]]:
    """Total and used memory in GB and load in percent for each GPU; empty without nvidia-smi."""
    tool = shutil.which("nvidia-smi")
    if not tool:
        return {}
    r = subprocess.run([tool, "--query-gpu=index,memory.total,memory.used,utilization.gpu", "--format=csv,noheader,nounits"],
                       capture_output=True, text=True)
    out = {}
    for line in r.stdout.splitlines():
        parts = [re.sub(r"[^\d.]", "", p) or "0" for p in line.split(",")]
        if len(parts) == 4:
            out[int(parts[0])] = {"total": float(parts[1]) / 1024, "used": float(parts[2]) / 1024, "load": float(parts[3])}
    return out


class Meter(threading.Thread):
    """Peak memory and mean load of the GPUs given to one job that has them alone."""

    def __init__(self, gpus: list[int]):
        super().__init__(daemon=True)
        self.gpus, self.halt = gpus, threading.Event()
        self.before, self.peak, self.loads = gpu_info(), 0.0, []

    def run(self) -> None:
        while not self.halt.wait(1):
            now = gpu_info()
            for g in self.gpus:
                if g in now and g in self.before:
                    self.peak = max(self.peak, now[g]["used"] - self.before[g]["used"])
                    self.loads.append(now[g]["load"])

    def finish(self) -> dict[str, float]:
        self.halt.set()
        self.join()
        return {"peak_gb": round(self.peak, 2), "load": round(sum(self.loads) / len(self.loads))} if self.loads else {}


def need_gb(job: dict, tries: dict[str, list[dict]], groups: dict[str, list[str]], busy: set[str]) -> tuple[float | None, str]:
    """Memory to reserve per GPU; None means the job gets its GPUs alone."""
    want, mine = job.get("gpu_gb"), tries[job["id"]]
    if want is None or (mine and mine[-1].get("oom")):
        return None, ""
    if want != "auto":
        return float(want), ""
    peaks = [a["peak_gb"] for n in groups[job["group"]] for a in tries[n] if a.get("ok") and a.get("peak_gb")]
    if peaks:
        return round(max(peaks) * 1.15 + 0.3, 2), ""
    if any(n in busy for n in groups[job["group"]]):
        return None, "waits while the first run measures its memory"
    return None, ""


def broken(agent: str, jobs: dict[str, dict], tries: dict[str, list[dict]], since: float) -> bool:
    """True when an agent's last attempts all ended empty-handed, as with an expired login, so the queue does not burn its tasks."""
    ended = sorted((a["end"], not a["ok"] and not a.get("files") and (a["exit"] != 0 or not jobs[n].get("plans")))
                   for n, rows in tries.items() for a in rows if a.get("agent") == agent and "end" in a and a["start"] >= since and a.get("exit") is not None)
    return len(ended) >= BREAK and all(empty for _, empty in ended[-BREAK:])


def place(job: dict, placed: dict[str, dict], jobs: dict[str, dict], tries: dict[str, list[dict]], groups: dict[str, list[str]],
          config: dict, gpus: dict[int, dict[str, float]], since: float = 0) -> tuple[dict | None, str]:
    """Where the job can start now, or the reason it has to wait."""
    have, limits = config.get("resources", {}), config.get("limits", {})
    active = [jobs[n] for n in placed]
    if len(placed) >= limits.get("parallel", 1):
        return None, "limits.parallel is reached"
    cores = have.get("cpus") or os.cpu_count() or 1
    if placed and sum(j.get("cpus", 1) for j in active) + job.get("cpus", 1) > cores:
        return None, f"needs {job.get('cpus', 1)} of {cores} CPU cores"
    for name, n in job.get("uses", {}).items():
        if sum(j.get("uses", {}).get(name, 0) for j in active) + n > have.get("slots", {}).get(name, 0):
            return None, f"waits for {name}"
    if job.get("lane"):  # candidates of one task race side by side; everything else takes turns in a lane
        racing = [j for j in jobs.values() if j.get("pick") and not tries[j["id"]] and any(tries[c] for c in j["pick"])]
        if any(j.get("lane") == job["lane"] and not (job.get("candidate") and j["group"] == job["group"]) for j in active) \
                or any(j["lane"] == job["lane"] and j["group"] != job["group"] for j in racing):
            return None, f"lane {job['lane']} is busy"
    if job.get("task"):
        if sum(bool(j.get("task")) for j in active) >= limits.get("agents", len(active) + 1):
            return None, "limits.agents is reached"
        used = sum(len(tries[n]) for n, j in jobs.items() if j.get("task"))
        used += sum(1 for n, p in placed.items() if jobs[n].get("task") and p.get("new"))
        if used >= limits.get("agent_runs", 0):
            return None, "limits.agent_runs is reached"
        agent = choose(job, next((one for one in config.get("lanes", []) if one["id"] == job.get("lane")), None), len(tries[job["id"]]) + 1)
        if broken(agent, jobs, tries, since):
            return None, f"agent {agent} failed {BREAK} times in a row without changing anything; check its command and login, then run again"
    if not job.get("gpus"):
        return {"gpus": [], "gb": None}, ""
    gb, reason = need_gb(job, tries, groups, set(placed))
    if reason:
        return None, reason
    free, why = [], ""
    for g in have.get("gpus", []):
        ours, info = [p for p in placed.values() if g in p["gpus"]], gpus.get(g)
        planned = sum(p["gb"] or 0 for p in ours)
        total = have.get("gpu_gb") or (info["total"] if info else 0)
        if any(p["gb"] is None for p in ours) or (gb is None and ours):
            why = why or "waits for a free GPU"
        elif gb is None and info and info["used"] > have.get("gpu_other_gb", 2):
            why = f"GPU {g} is in use by other programs ({info['used']:.1f} GB)"
        elif gb is not None and (planned + gb > total or (info and info["total"] - info["used"] < gb)):
            why = f"needs {gb:.1f} GB on a GPU"
        else:
            free.append((planned, g))
    if len(free) < job["gpus"]:
        return None, why or f"needs {job['gpus']} GPUs"
    return {"gpus": sorted(g for _, g in sorted(free)[:job["gpus"]]), "gb": gb}, ""


def environment(job: dict, place: dict, config: dict) -> dict[str, str]:
    """Show a job only its own GPUs and cores, so jobs side by side do not slow or crash each other."""
    env = {name: str(job["cpus"]) for name in THREADS} if job.get("cpus") else {}
    if place["gpus"]:
        env |= {"CUDA_DEVICE_ORDER": "PCI_BUS_ID", "CUDA_VISIBLE_DEVICES": ",".join(map(str, place["gpus"])),
                "JOB_GPU_GB": "" if place["gb"] is None else str(place["gb"])}
    elif config.get("resources", {}).get("gpus"):
        env["CUDA_VISIBLE_DEVICES"] = "-1"
    return env


def hint(group: list[dict], tries: dict[str, list[dict]], gpus: dict[int, dict[str, float]]) -> str:
    """Say when measured runs left most of a GPU unused although the group runs one at a time."""
    runs = [a for j in group if j.get("gpus") and j.get("gpu_gb") is None for a in tries[j["id"]] if a.get("ok") and a.get("peak_gb")]
    total = min((g["total"] for g in gpus.values()), default=0)
    if not runs or not total:
        return ""
    peak, load = max(a["peak_gb"] for a in runs), sum(a["load"] for a in runs) / len(runs)
    if peak * 2.5 > total or load > 60:
        return ""
    return f"{group[0]['group']} used {peak:.1f} of {total:.0f} GB at {load:.0f}% load; \"gpu_gb\": \"auto\" would run several per GPU"
