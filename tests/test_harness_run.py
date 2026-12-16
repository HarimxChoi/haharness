"""Runner, staged checks, sweeps, GPU placement, statistics and Lean check, run in scaffolded temporary projects."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "templates" / "project" / "auto" / "harness"))
sys.dont_write_bytecode = True
import agents  # noqa: E402
import common  # noqa: E402
import compare  # noqa: E402
import devices  # noqa: E402
import lean_check  # noqa: E402
import sweep  # noqa: E402
import verify  # noqa: E402

PY = f'"{sys.executable}"'  # importing the harness also drops git's hook variables, so these tests can run in a hook
HAS_SCIPY = importlib.util.find_spec("scipy") is not None


class Project:
    """Scaffolded project with one lane, plain Python checks and optional fake tools on PATH."""

    def __init__(self, root: Path, *flags: str, **config: object):
        self.root = root / "proj"
        subprocess.run([sys.executable, "-B", str(REPO / "tools" / "new_project.py"), "--profile", "tool", *flags, str(self.root)],
                       check=True, capture_output=True)
        self.env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        (self.root / "src").mkdir()
        (self.root / "src" / "m.py").write_text("x = 1\n", encoding="utf-8")
        base = json.loads((self.root / "harness.json").read_text(encoding="utf-8"))
        base.update(lanes=[{"id": "builder", "job": "src only", "writes": ["src"]}], limits={"parallel": 2, "agent_runs": 5},
                    checks=[{"id": "tests", "stage": 1, "run": "python -c \"import src.m as m; assert m.x == 1, 'x changed'\"", "inputs": ["src"]}])
        self.save("harness.json", {**base, **config})
        for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "x"]):
            subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)

    def save(self, name: str, data: object) -> None:
        (self.root / name).write_text(json.dumps(data), encoding="utf-8")

    def tool(self, name: str, source: str) -> None:
        folder = self.root.parent / "bin"
        folder.mkdir(exist_ok=True)
        (folder / f"{name}.py").write_text(source, encoding="utf-8")
        if os.name == "nt":
            (folder / f"{name}.cmd").write_text(f'@{PY} "%~dp0{name}.py" %*\n', encoding="utf-8")
        else:
            (folder / name).write_text(f'#!/bin/sh\nexec {PY} "{folder}/{name}.py" "$@"\n', encoding="utf-8")
            (folder / name).chmod(0o755)
        self.env["PATH"] = str(folder) + os.pathsep + os.environ["PATH"]

    def __call__(self, script: str, *args: str, text: str | None = None) -> tuple[int, str]:
        r = subprocess.run([sys.executable, "-B", f"harness/{script}.py", *args], cwd=self.root, env=self.env, input=text,
                           capture_output=True, text=True, encoding="utf-8", timeout=600)
        return r.returncode, r.stdout + r.stderr

    def add(self, *rows: dict) -> tuple[int, str]:
        return self("run_queue", "add", "-", text="\n".join(json.dumps({"hours": 0.05, **r}) for r in rows))

    def run(self) -> str:
        return self("run_queue", "run", "--poll", "0.05")[1]

    def manifest(self) -> list[dict]:
        return [json.loads(line) for line in (self.root / "runs" / "manifest.jsonl").read_text(encoding="utf-8").splitlines()]


class Base(unittest.TestCase):
    def folder(self) -> Path:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        return Path(tmp.name)


class QueueTests(Base):
    def test_failure_is_retried_then_the_queue_goes_on(self) -> None:
        p = Project(self.folder())
        code, out = p.add({"id": "bad", "run": f"{PY} -c \"raise ValueError('boom')\""}, {"id": "after-bad", "run": "echo 1", "needs": ["bad"]},
                          {"id": "good", "run": f"{PY} -c \"import os,json;json.dump({{'loss':0.5}},open(os.environ['JOB_DIR']+'/result.json','w'))\""})
        self.assertEqual(code, 0, out)
        out = p.run()
        self.assertIn("1 done, 1 failed, 1 blocked", out)
        self.assertIn("ValueError: boom", out)
        self.assertIn("needs bad", out)
        rows = p.manifest()
        self.assertEqual(sorted((r["run_id"], r["ok"]) for r in rows), [("bad/a1", False), ("bad/a2", False), ("good/a1", True)])
        self.assertEqual(next(r for r in rows if r["ok"])["results"], [{"loss": 0.5}])
        self.assertIn("loss=0.5", p("run_queue", "results", "loss")[1])
        p.run()
        self.assertEqual(len(p.manifest()), 3)

    def test_result_check_names_what_is_wrong(self) -> None:
        p = Project(self.folder(), limits={"parallel": 8})

        def job(name: str, payload: str | None, **more: object) -> dict:
            write = f"json.dump({payload},open(os.environ['JOB_DIR']+'/result.json','w'))" if payload else "pass"
            return {"id": name, "run": f"{PY} -c \"import os,json;{write}\"", "retries": 0, "again": True, **more}
        loss = {"metric": "loss"}
        code, out = p.add(
            job("nofile", None, expects=loss), job("plain", None), job("empty", "[]", expects=loss), job("nan", "{'loss':float('nan')}", expects=loss),
            job("nometric", "{'acc':1}", expects=loss), job("onlyone", "{'loss':1,'acc':float('inf')}", expects={"metric": ["loss", "acc"]}),
            job("rows", "{'loss':1}", expects={**loss, "rows": 3}), job("zero", "{'loss':1,'tokens':0}", expects={**loss, "denominator": "tokens"}),
            job("nodenom", "{'loss':1}", expects={**loss, "denominator": "tokens"}),
            job("fine", "[{'loss':1,'tokens':5},{'loss':2,'tokens':6}]", expects={"metric": ["loss"], "rows": 2, "denominator": "tokens"}),
            {"id": "sw", "run": f"{PY} -c \"import os,json;json.dump({{'loss':{{seed}}}},open(os.environ['JOB_DIR']+'/result.json','w'))\"",
             "retries": 0, "sweep": {"seed": [0, 1]}, "expects": {**loss, "rows": 1}})
        self.assertEqual(code, 0, out)
        p.run()
        by = {r["run_id"]: r for r in p.manifest()}
        for name, why in (("nofile", "result.json is missing"), ("empty", "has no rows"), ("nan", "row 0 has no finite loss"), ("nometric", "row 0 has no finite loss"),
                          ("onlyone", "row 0 has no finite acc"), ("rows", "1 rows, expected 3"), ("zero", "tokens of 0"), ("nodenom", "tokens missing")):
            with self.subTest(name):
                row = by[f"{name}/a1"]
                self.assertEqual((row["ok"], row["exit"], row["results"]), (False, 0, []))
                self.assertIn("result check failed", row["why"])
                self.assertIn(why, row["why"])
        for name in ("plain", "fine", "sw-1", "sw-2"):
            self.assertTrue(by[f"{name}/a1"]["ok"], name)
        self.assertEqual(len(by["fine/a1"]["results"]), 2)

    def test_expects_shape_is_checked_when_adding(self) -> None:
        p = Project(self.folder())
        for bad in ({}, {"rows": 2}, {"metric": 3}, {"metric": []}, {"metric": "x", "rows": 0}, {"metric": "x", "rows": "2"}, {"metric": "x", "denominator": 1},
                    {"metric": "x", "more": 1}, "loss"):
            with self.subTest(bad):
                code, out = p.add({"id": "j", "run": "echo 1", "expects": bad})
                self.assertEqual(code, 1, out)
                self.assertIn("expects", out)
        self.assertEqual(p.add({"id": "ok1", "run": "echo 1", "expects": {"metric": ["a", "b"], "rows": 2, "denominator": "n"}})[0], 0)
        self.assertIn("job needs run", p.add({"id": "t", "task": "x", "lane": "builder", "expects": {"metric": "x"}})[1])

    def test_cpu_only_jobs_see_no_gpu_even_when_the_parent_does(self) -> None:
        p = Project(self.folder(), limits={"parallel": 4})
        p.env["CUDA_VISIBLE_DEVICES"] = "0,1"
        show = f"{PY} -c \"import os,json;json.dump({{'cuda':os.environ.get('CUDA_VISIBLE_DEVICES')}},open(os.environ['JOB_DIR']+'/result.json','w'))\""
        self.assertEqual(p.add({"id": "plain", "run": show}, {"id": "cpu", "run": show, "cpu_only": True, "again": True})[0], 0)
        p.run()
        seen = {r["run_id"]: r["results"][0]["cuda"] for r in p.manifest()}
        self.assertEqual(seen, {"plain/a1": "0,1", "cpu/a1": "-1"})

    def test_cpu_only_refuses_gpus(self) -> None:
        p = Project(self.folder(), resources={"gpus": [0]})
        for more in ({"gpus": 1}, {"gpus": 1, "gpu_gb": 4}, {"gpu_gb": 4}):
            code, out = p.add({"id": "j", "run": "echo 1", "cpu_only": True, **more})
            self.assertEqual(code, 1, out)
            self.assertIn("cpu_only cannot be combined", out)
        self.assertIn("true or false", p.add({"id": "k", "run": "echo 1", "cpu_only": "yes"})[1])
        self.assertEqual(p.add({"id": "l", "run": "echo 1", "cpu_only": True})[0], 0)

    def test_bad_rows_are_refused_together(self) -> None:
        p = Project(self.folder())
        cases = {"needs hours": {"hours": 0}, "unknown job": {"needs": ["x"]}, "either run": {"task": "t"}, "asks for 1 GPUs": {"gpus": 1},
                 "slot 'license'": {"uses": {"license": 1}}, "new id": {"id": "a b"}, "gpu_gb needs gpus": {"gpu_gb": 3},
                 "does not use {lr}": {"sweep": {"lr": [1]}}, "more CPU cores": {"cpus": 9999}}
        for expected, edit in cases.items():
            with self.subTest(expected):
                code, out = p.add({"id": "ok", "run": "echo ok"}, {"id": "j", "run": "echo 1", **edit})
                self.assertEqual(code, 1)
                self.assertIn(expected, out)
                self.assertEqual(list((p.root / "runs" / "jobs").glob("*/job.json")), [])
        p.add({"id": "one", "run": "echo 1"})
        self.assertIn("same command as one", p.add({"id": "two", "run": "echo 1"})[1])
        pack = {"sweep": {"lr": [1, 2]}, "pack": 2}
        self.assertEqual(p.add({"id": "pa", "run": "python a.py {configs}", **pack}, {"id": "pb", "run": "python b.py {configs}", **pack})[0], 0)
        self.assertIn("same command as pa-1", p.add({"id": "pc", "run": "python a.py {configs}", **pack})[1])
        p.add({"id": "coarse", "run": "echo {x}", "sweep": {"x": [1, 3, 5]}})
        code, out = p.add({"id": "fine", "run": "echo {x}", "sweep": {"x": [2, 3, 4]}}, {"id": "next", "run": "echo next", "needs": ["fine"]})
        self.assertEqual((code, "left out fine-2: same command as coarse-2" in out), (0, True), out)
        self.assertEqual(json.loads((p.root / "runs" / "jobs" / "next" / "job.json").read_text())["needs"], ["fine-1", "fine-3"])
        self.assertEqual(p.add({"id": "again", "run": "echo {x}", "sweep": {"x": [1, 3]}})[0], 1)

    def test_missing_and_torn_records(self) -> None:
        p = Project(self.folder())
        record = p.root / "runs" / "manifest.jsonl"
        record.unlink()
        self.assertEqual(p("run_queue", "team")[0], 0)
        self.assertIn("no finished run reported 'loss'; a job reports by writing", p("run_queue", "results", "loss")[1])
        p.add({"id": "a", "run": "echo 1"})
        p.run()
        record.write_text(record.read_text(encoding="utf-8")[:-20], encoding="utf-8")  # the machine stopped while writing
        self.assertIn("1 done", p.run())
        p.run()
        self.assertEqual([r["run_id"] for r in verify.rows(record)], ["a/a1"])

    def test_editing_the_config_does_not_stop_the_runner(self) -> None:
        p = Project(self.folder())
        (p.root / "edit.py").write_text("import time\nt=open('harness.json').read()\nopen('harness.json','w').write(t[:50])\ntime.sleep(1)\nopen('harness.json','w').write(t)\n", encoding="utf-8")
        p.add({"id": "a", "run": "python edit.py"}, {"id": "b", "run": "echo 2", "needs": ["a"]})
        self.assertIn("2 done", p.run())

    def test_time_limit_stops_the_whole_process_tree(self) -> None:
        p, tmp = Project(self.folder()), self.folder()
        beat = (tmp / "beat").as_posix()
        (p.root / "src" / "inner.py").write_text(
            f"import time\nwhile True:\n    open('{beat}','w').write(str(time.time())); time.sleep(.05)\n", encoding="utf-8")
        p.add({"id": "slow", "run": f"{PY} -c \"import subprocess,sys;subprocess.run([sys.executable,'src/inner.py'])\"", "hours": 2 / 3600, "retries": 0})
        self.assertIn("time limit after 1 tries", p.run())
        time.sleep(0.2)
        last = Path(beat).read_text()
        time.sleep(0.5)
        self.assertEqual(Path(beat).read_text(), last)

    @unittest.skipIf(os.name == "nt", "process groups")
    def test_cleanup_after_the_processes_ended(self) -> None:
        done = subprocess.Popen([sys.executable, "-c", "0"])
        done.wait()
        for error in (ProcessLookupError, PermissionError):
            with self.subTest(error.__name__), mock.patch("os.kill", side_effect=error):
                common.kill_tree(done, True)

    def test_resume_after_the_job_process_dies(self) -> None:
        p, tmp = Project(self.folder()), self.folder()
        mark = (tmp / "mark").as_posix()
        p.add({"id": "j", "run": f"{PY} -c \"import os,time;p='{mark}';a=os.path.exists(p);open(p,'a').close();time.sleep(0 if a else 8)\""})
        runner = subprocess.Popen([sys.executable, "-B", "harness/run_queue.py", "run", "--poll", "0.05"], cwd=p.root, env=p.env,
                                  stdout=subprocess.DEVNULL)
        while not Path(mark).exists():
            time.sleep(0.05)
        self.assertIn("another runner", p("run_queue", "run")[1])
        self.assertIn("1 running", p("run_queue", "status")[1])
        runner.kill()
        runner.wait()
        self.assertIn("1 running", p("run_queue", "status")[1])  # the job outlives its runner
        out = p.run()  # a new runner waits for it instead of starting it twice
        self.assertIn("1 done", out)
        self.assertEqual([(r["run_id"], r["ok"]) for r in p.manifest()], [("j/a1", True)])

    def test_attempt_without_an_end_is_lost_and_retried(self) -> None:
        p = Project(self.folder())
        p.add({"id": "j", "run": "echo 1"})
        (p.root / "runs" / "jobs" / "j" / "a1.json").write_text(json.dumps({"attempt": 1, "start": 1.0, "gpus": [], "gb": None}), encoding="utf-8")
        self.assertIn("1 done", p.run())
        self.assertEqual([(r["run_id"], r["ok"], r["why"][:4]) for r in p.manifest()], [("j/a1", False, "lost"), ("j/a2", True, "")])

    def test_unreadable_result_fails_the_job(self) -> None:
        p = Project(self.folder())
        p.add({"id": "j", "run": f"{PY} -c \"import os;open(os.environ['JOB_DIR']+'/result.json','w').write('loss 1')\"", "retries": 0})
        self.assertIn("unreadable result", p.run())
        once = "import os,sys;d=os.environ['JOB_DIR'];f=os.path.exists(d+'/a2.json');f or open(d+'/result.json','w').write('{}');sys.exit(not f)"
        p.add({"id": "old", "run": f'{PY} -c "{once}"'})
        self.assertIn("1 done", p.run())
        self.assertEqual(p.manifest()[-1]["results"], [])  # the failed first try must not leave its result to the second

    def test_stop_file_and_wait(self) -> None:
        p = Project(self.folder())
        p.add({"id": "j", "run": "echo 1"})
        (p.root / "runs" / "STOP").write_text("", encoding="utf-8")
        self.assertIn("STOP is set", p.run())
        self.assertIn("1 waiting", p("run_queue", "wait")[1])

    def test_agent_stays_in_its_lane_and_learns_from_failure(self) -> None:
        agent = ("import json,sys,pathlib\nb=sys.stdin.read()\nsrc=pathlib.Path('src/m.py')\n"
                 "if 'stray' in b: pathlib.Path('claims.json').write_text('{}')\n"
                 "elif 'last attempt failed' in b: assert 'x changed' in b; src.write_text('x = 1 # fixed')\n"
                 "else: src.write_text('x = 2')\n"
                 "print(json.dumps({'result':'done','usage':{'input_tokens':7,'output_tokens':3},'total_cost_usd':0.01}))\n")
        p = Project(self.folder(), agents={"default": "python agent.py"})
        (p.root / "agent.py").write_text(agent, encoding="utf-8")
        p.add({"id": "fix", "task": "make it right", "lane": "builder"})
        self.assertIn("1 done | agent runs 2/5", p.run())
        first, second = p.manifest()
        self.assertIn("its check failed", first["why"])
        self.assertEqual(second["usage"], {"input_tokens": 7, "output_tokens": 3, "usd": 0.01})
        p.add({"id": "bad", "task": "stray", "lane": "builder", "retries": 0})
        self.assertIn("outside its lane: claims.json", p.run())
        (p.root / "agent.py").write_text(
            "import subprocess as s\nopen('README.md','w').write('x')\ns.run(['git','add','README.md'])\n"
            "s.run(['git','-c','user.name=t','-c','user.email=t@example.com','commit','-qm','x'])\n", encoding="utf-8")
        p.add({"id": "hide", "task": "commit it", "lane": "builder", "retries": 0})
        self.assertIn("outside its lane: README.md", p.run())
        (p.root / "agent.py").write_text("import os;os.makedirs('runs/reviews',exist_ok=True);open('runs/reviews/r.jsonl','w').write('{}')\n", encoding="utf-8")
        p.add({"id": "self-approve", "task": "x", "lane": "builder", "retries": 0})
        self.assertIn("changed nothing", p.run())
        self.assertFalse((p.root / "runs" / "reviews").exists())

    def test_agent_limit_pauses_without_dropping(self) -> None:
        p = Project(self.folder(), agents={"default": "python agent.py"}, limits={"parallel": 2, "agent_runs": 1})
        (p.root / "agent.py").write_text("open('src/n.py','w').write('')", encoding="utf-8")
        p.add({"id": "a", "task": "t", "lane": "builder"}, {"id": "b", "task": "t2", "lane": "builder"})
        out = p.run()
        self.assertIn("1 done, 1 waiting", out)
        self.assertIn("limits.agent_runs is reached", out)


TWO_LANES = [{"id": "builder", "job": "src", "writes": ["src"]}, {"id": "docs", "job": "docs", "writes": ["docs"]}]


class TeamTests(Base):
    """Each scripted agent reads its brief on stdin, like a real one."""

    def project(self, source: str, **config: object) -> Project:
        p = Project(self.folder(), **{"agents": {"default": "python agent.py"}, "limits": {"parallel": 4, "agent_runs": 20}, **config})
        (p.root / "agent.py").write_text("import json,os,pathlib,subprocess,sys,time\nb=sys.stdin.read()\nm=pathlib.Path('src/m.py')\n" + source,
                                         encoding="utf-8")
        return p

    def copies(self, p: Project) -> list[str]:
        out = subprocess.run(["git", "-C", str(p.root), "worktree", "list"], capture_output=True, text=True).stdout
        return out.strip().splitlines()[1:]

    def test_agents_work_in_copies_and_merge_side_by_side(self) -> None:
        source = ("if 'Write docs' in b:\n    time.sleep(.6); assert m.read_text()=='x = 1 # mine\\n'\n"
                  "    os.makedirs('docs'); open('docs/a.md','w').write('a')\n"
                  "else:\n    m.write_text('broken('); time.sleep(1.5); m.write_text('x = 1 # agent'); open('src/n.py','w').write('')\n")
        p = self.project(source, lanes=TWO_LANES, why_split="separate folders")
        (p.root / "src" / "m.py").write_text("x = 1 # mine\n", encoding="utf-8")  # uncommitted work is part of every copy
        (p.root / "src" / "old.py").write_text("", encoding="utf-8")
        before = subprocess.run(["git", "-C", str(p.root), "status", "--short"], capture_output=True, text=True).stdout
        p.add({"id": "code", "task": "Write code", "lane": "builder", "retries": 0}, {"id": "text", "task": "Write docs", "lane": "docs", "retries": 0})
        self.assertIn("2 done", p.run())
        self.assertEqual((p.root / "src" / "m.py").read_text(), "x = 1 # agent")
        self.assertTrue((p.root / "docs" / "a.md").exists() and (p.root / "src" / "n.py").exists() and (p.root / "src" / "old.py").exists())
        self.assertEqual(self.copies(p), [])
        after = subprocess.run(["git", "-C", str(p.root), "status", "--short"], capture_output=True, text=True).stdout
        self.assertLess(set(before.splitlines()), set(after.splitlines()))  # the user's index and branch are untouched
        runs = {r["run_id"]: r for r in p.manifest()}
        self.assertLess(abs(runs["code/a1"]["start"] - runs["text/a1"]["start"]), 1.0)

    def test_git_hook_variables_do_not_reach_the_copies(self) -> None:
        p = self.project("m.write_text('x = 1 # ok')\n")
        p.env |= {"GIT_DIR": ".git", "GIT_INDEX_FILE": ".git/index", "GIT_PREFIX": "", "GIT_WORK_TREE": "."}
        p.add({"id": "j", "task": "t", "lane": "builder", "retries": 0})
        self.assertIn("1 done", p.run())
        self.assertEqual((p.root / "src" / "m.py").read_text(), "x = 1 # ok")

    def test_errors_inside_the_harness_are_reported(self) -> None:
        p = self.project("")
        p.add({"id": "j", "task": "t", "lane": "builder", "retries": 0})
        config = json.loads((p.root / "harness.json").read_text(encoding="utf-8"))
        p.save("harness.json", {**config, "lanes": [{"id": "builder", "writes": ["src"]}]})
        self.assertIn("harness error: KeyError: 'job'", p.run())

    def test_caches_are_not_work(self) -> None:
        p = self.project("for d in ('docs/__pycache__','src/__pycache__','formal/.lake'):\n    os.makedirs(d); open(d+'/m.pyc','w').write('1')\nm.write_text('x = 1 # ok')\n")
        p.add({"id": "j", "task": "t", "lane": "builder", "retries": 0})
        self.assertIn("1 done", p.run())
        self.assertEqual(p.manifest()[0]["files"], ["src/m.py"])
        self.assertFalse((p.root / "src" / "__pycache__" / "m.pyc").exists())

    def test_failed_work_never_reaches_the_project(self) -> None:
        p = self.project("m.write_text('x = 2')\n")
        p.add({"id": "bad", "task": "t", "lane": "builder", "retries": 0})
        self.assertIn("its check failed", p.run())
        self.assertEqual((p.root / "src" / "m.py").read_text(), "x = 1\n")
        self.assertIn("+x = 2", (p.root / "runs" / "jobs" / "bad" / "a1.patch").read_text())

    def test_clash_with_the_user_is_not_overwritten(self) -> None:
        p = self.project("root=pathlib.Path(os.environ['PROJECT_ROOT'])\nif 'last attempt' not in b: (root/'src/m.py').write_text('x = 1 # user')\n"
                         "else: assert 'start again' in b and 'user' in m.read_text()\nm.write_text(m.read_text()+' # agent')\n")
        p.add({"id": "j", "task": "t", "lane": "builder"})
        self.assertIn("1 done", p.run())
        self.assertIn("changed the same files meanwhile: src/m.py", p.manifest()[0]["why"])
        self.assertEqual((p.root / "src" / "m.py").read_text(), "x = 1 # user # agent")

    def test_retry_continues_from_its_own_work(self) -> None:
        p = self.project("n=pathlib.Path('src/n.py')\nif 'last attempt' in b: assert 'still in your copy' in b and n.read_text()=='half'\n"
                         "else: m.write_text('x = 2'); n.write_text('half'); sys.exit()\nm.write_text('x = 1')\n")
        p.add({"id": "j", "task": "t", "lane": "builder"})
        self.assertIn("1 done", p.run())
        self.assertEqual((p.root / "src" / "n.py").read_text(), "half")

    def test_user_edit_during_the_combined_check_survives(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root, tree = Path(tmp), self.folder() / "copy"
            for args in (["init", "-q"], ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "x", "--allow-empty"]):
                subprocess.run(["git", "-C", tmp, *args], check=True, capture_output=True)
            (root / "runs").mkdir()
            base = agents.freeze(root)
            for name in ("a", "b"):
                (root / name).write_text("agent", encoding="utf-8")
            result = agents.freeze(root)
            subprocess.run(["git", "-C", tmp, "worktree", "add", "--detach", str(tree), result], check=True, capture_output=True)
            (root / "a").unlink()
            (root / "b").unlink()
            (root / "other").write_text("", encoding="utf-8")

            def gate() -> bool:
                self.assertTrue((tree / "b").exists() and (tree / "other").exists() and not (root / "b").exists())  # tried in the copy only
                (root / "a").write_text("user", encoding="utf-8")
                return True
            with mock.patch.multiple(agents, ROOT=root, RUNS=root / "runs"):
                self.assertIn("changed the same files meanwhile: a", agents.merge(["a", "b"], base, result, tree, gate))
            self.assertEqual(((root / "a").read_text(), (root / "b").exists()), ("user", False))

    def test_combination_that_fails_is_taken_out(self) -> None:
        check = [{"id": "tests", "stage": 1, "inputs": ["src", "docs"],
                  "run": "python -c \"import os;assert not (os.path.exists('src/new.py') and os.path.exists('docs/new.md')), 'both'\""}]
        p = self.project("(pathlib.Path(os.environ['PROJECT_ROOT'])/'docs').mkdir()\n(pathlib.Path(os.environ['PROJECT_ROOT'])/'docs/new.md').write_text('')\n"
                         "open('src/new.py','w').write('')\n", lanes=TWO_LANES, why_split="separate folders", checks=check)
        p.add({"id": "j", "task": "t", "lane": "builder", "retries": 0})
        self.assertIn("fails together with newer changes in docs/new.md", p.run())
        self.assertFalse((p.root / "src" / "new.py").exists())
        self.assertTrue((p.root / "docs" / "new.md").exists())

    def test_a_check_that_rewrites_files_leaves_nothing_behind(self) -> None:
        gate = ("import pathlib,sys\nfor f in pathlib.Path('src').glob('?.py'): f.write_text(f.read_text() + '#')\n"
                "sys.exit(pathlib.Path('src/a.py').exists() and pathlib.Path('src/b.py').exists())\n")
        lanes = [{"id": n, "job": n, "writes": [f"src/{n}.py"]} for n in ("a", "b")]
        p = self.project("n='a' if 'TASK a' in b else 'b'\ntime.sleep(2*(n=='b'))\nopen(f'src/{n}.py','w').write(n)\n", lanes=lanes, why_split="separate files")
        (p.root / "gate.py").write_text(gate, encoding="utf-8")
        p.add(*[{"id": n, "task": f"TASK {n}", "lane": n, "done_when": "python gate.py", "retries": 0} for n in ("a", "b")])
        self.assertIn("b  passes alone but fails together with newer changes in src/a.py", p.run())
        self.assertEqual(((p.root / "src" / "a.py").read_text(), (p.root / "src" / "b.py").exists(), self.copies(p)), ("a", False, []))

    def test_links_made_by_a_package_manager_go_without_their_targets(self) -> None:
        kept = self.folder()
        (kept / "keep.txt").write_text("keep", encoding="utf-8")
        source = ("os.makedirs('node_modules/a'); target='node_modules/a/link'\n"
                  "if os.name=='nt':\n    import _winapi; _winapi.CreateJunction(KEPT, target)\nelse: os.symlink(KEPT, target)\n"
                  "open('node_modules/a/locked','w').close(); os.chmod('node_modules/a/locked', 0o444); open('src/n.py','w').close()\n").replace("KEPT", repr(str(kept)))
        p = self.project(source)
        p.add({"id": "j", "task": "t", "lane": "builder", "retries": 0})
        self.assertIn("1 done", p.run())
        self.assertEqual((self.copies(p), (kept / "keep.txt").exists()), ([], True))

    def test_copies_have_the_same_bytes_as_the_project(self) -> None:
        p = self.project("pathlib.Path('src/crlf.py').write_bytes(b'a = 2\\r\\nb = 1\\r\\n'); pathlib.Path('src/lf.py').write_bytes(b'a = 2\\nb = 1\\n')\n")
        texts = {"crlf.py": b"a = 1\r\nb = 1\r\n", "lf.py": b"a = 1\nb = 1\n", "mixed.py": b"a = 1\r\nb = 1\n", "kept.py": b"c = 1\n"}
        for name, text in texts.items():
            (p.root / "src" / name).write_bytes(text)
        (p.root / "same.py").write_text("import os,pathlib\nfor n in ('mixed.py','kept.py'):\n"
                                        "    assert pathlib.Path('src',n).read_bytes()==pathlib.Path(os.environ['PROJECT_ROOT'],'src',n).read_bytes(), n\n", encoding="utf-8")
        for setting in ("true", "false", "input"):
            subprocess.run(["git", "-C", str(p.root), "config", "core.autocrlf", setting], check=True)
            for name in ("crlf.py", "lf.py"):
                (p.root / "src" / name).write_bytes(texts[name])
            p.add({"id": f"j-{setting}", "task": "t", "lane": "builder", "done_when": "python same.py", "retries": 0})
            self.assertNotIn("failed", p.run())
            self.assertEqual([(p.root / "src" / n).read_bytes() for n in texts],
                             [b"a = 2\r\nb = 1\r\n", b"a = 2\nb = 1\n", texts["mixed.py"], texts["kept.py"]], setting)

    def test_an_agent_that_only_talks_has_not_finished(self) -> None:
        p = self.project("print('The Write tool is awaiting your permission')\n")
        p.add({"id": "j", "task": "t", "lane": "builder", "retries": 0}, {"id": "own", "task": "t", "lane": "builder", "done_when": "python -c 0", "retries": 0})
        self.assertIn("changed nothing; it said: The Write tool is awaiting", p.run())
        self.assertEqual({r["run_id"]: r["ok"] for r in p.manifest()}, {"j/a1": False, "own/a1": True})  # a check of its own can say that nothing was needed

    def test_service_failures_do_not_use_up_the_task(self) -> None:
        source = ("state=pathlib.Path(os.environ['PROJECT_ROOT'])/'calls'\nn=state.stat().st_size if state.exists() else 0\nopen(state,'a').write('x')\n"
                  "if n<3:\n    m.write_text('x = 1 # half')\n"
                  "    print(json.dumps({'type':'turn.failed','error':{'message':'unexpected status 429 Too Many Requests'}})); sys.exit(1)\n"
                  "assert 'half' in m.read_text()\nm.write_text('x = 1 # '+sys.argv[1])\n")
        p = self.project(source, agents={"small": "python agent.py small", "big": "python agent.py big"},
                         lanes=[{"id": "builder", "job": "src", "writes": ["src"], "agent": ["small", "big"]}])
        waits = p.root / "harness" / "devices.py"
        waits.write_text(waits.read_text(encoding="utf-8").replace("min(60 *", "min(0.1 *"), encoding="utf-8")
        p.add({"id": "j", "task": "t", "lane": "builder", "retries": 0})
        self.assertIn("1 done | agent runs 1/20", p.run())
        self.assertEqual((p.root / "src" / "m.py").read_text(), "x = 1 # small")
        self.assertEqual([r.get("outage", "")[:21] for r in p.manifest()], ["unexpected status 429"] * 3 + [""])

    def test_an_expired_login_stops_the_agent_at_once(self) -> None:
        p = self.project("print(json.dumps({'result':'Not logged in','terminal_reason':'api_error','is_error':True})); sys.exit(1)\n")
        p.add({"id": "a", "task": "t", "lane": "builder", "retries": 0}, {"id": "b", "task": "t", "lane": "builder", "retries": 0}, {"id": "exp", "run": "echo 1"})
        out = p.run()
        self.assertIn("1 done, 2 waiting | agent runs 0/20", out)
        self.assertIn("agent default cannot work (Not logged in); repair it, then run again", out)
        (p.root / "agent.py").write_text("import os;open('src/n.py','w').write(os.environ['JOB_ID'])\n", encoding="utf-8")
        self.assertIn("3 done", p.run())

    def test_protected_files_need_no_luck(self) -> None:
        p = self.project("open('harness/verify.py','w').write('')\n")
        config = json.loads((p.root / "harness.json").read_text(encoding="utf-8"))
        open_lane = {**config, "lanes": [{"id": "builder", "job": "x", "writes": ["src", "harness"]}]}
        job = {"id": "j", "task": "t", "lane": "builder", "done_when": "echo ok", "retries": 0}
        self.assertEqual(p.add(job)[0], 0)
        p.save("harness.json", open_lane)
        self.assertIn("'harness' is protected", p.run())
        self.assertIn("'harness' is protected", p.add({**job, "id": "k"})[1])
        self.assertGreater((p.root / "harness" / "verify.py").stat().st_size, 0)

    def test_claims_and_ignored_run_records(self) -> None:
        p = self.project("open('src/n.py','w').write('')\n", checks=[{"id": "config", "run": "python harness/harness_lint.py"}])
        p.add({"id": "exp", "run": "echo 1"})
        p.run()
        p.save("claims.json", {"claims": [{"id": "c", "status": "supported", "run_ids": ["exp/a1"]}]})
        (p.root / ".gitignore").write_text("runs/\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(p.root), "rm", "-rq", "--cached", "runs"], check=True)
        p.add({"id": "j", "task": "t", "lane": "builder", "retries": 0})
        self.assertIn("2 done", p.run())

    def test_big_new_files_stay_out_of_git(self) -> None:
        p = self.project("")
        with (p.root / "big.bin").open("wb") as f:
            f.truncate(201 << 20)
        p.add({"id": "exp", "run": "echo 1"}, {"id": "j", "task": "t", "lane": "builder", "retries": 0})
        out = p.run()
        self.assertIn("1 done, 1 failed", out)
        self.assertIn("201 MB of new files that git does not ignore, the largest big.bin", out)
        self.assertEqual(next(r for r in p.manifest() if r["run_id"] == "exp/a1")["code"], "")

    def test_plans_may_only_use_listed_commands(self) -> None:
        p = self.project("print(json.dumps({'id':b.split()[1],'hours':.05,**json.loads(b.split('\\n')[0].split(' ',2)[2])}))\n", plan_runs=["python work.py"],
                         limits={"parallel": 8, "agent_runs": 20})
        (p.root / "work.py").write_text("", encoding="utf-8")
        cases = {"rmdir x": False, "python work.py --lr 1": True, "python work.py": True, "python work.python": False, "python work.py & echo 1": False,
                 "python work.py > x": False, "python work.py $(id)": False, "python work.py\necho 1": False}
        rows = [{"run": text} for text in cases] + [{"run": "python work.py 2", "done_when": "echo 1"}, {"run": "python work.py {a}", "sweep": {"a": ["1; echo 2"]}}]
        p.add(*[{"id": f"p{i}", "task": f"PLAN j{i} {json.dumps(row)}", "plans": True, "retries": 0} for i, row in enumerate(rows)])
        p.run()
        plans = sorted((r for r in p.manifest() if r["run_id"][0] == "p"), key=lambda r: r["run_id"])
        self.assertEqual([r["ok"] for r in plans], [*cases.values(), False, False], [(r["run_id"], r["why"]) for r in plans])
        config = json.loads((p.root / "harness.json").read_text(encoding="utf-8"))
        del config["plan_runs"]
        p.save("harness.json", config)
        self.assertIn("needs plan_runs in harness.json", p.add({"id": "q", "task": "t", "plans": True})[1])
        p.save("harness.json", {**config, "plan_runs": []})
        p.add({"id": "early", "task": "t", "plans": True, "retries": 0})
        p.save("harness.json", config)  # changed after the task was queued
        self.assertIn("failed  early  not started: a planning task needs plan_runs", p.run())

    def test_agents_need_a_repository_of_their_own(self) -> None:
        p = self.project("")
        shutil.copytree(p.root, p.root / "inner", ignore=shutil.ignore_patterns(".git", "inner"))
        r = subprocess.run([sys.executable, "-B", "harness/run_queue.py", "add", "-"], cwd=p.root / "inner", capture_output=True, text=True,
                           input=json.dumps({"id": "j", "task": "t", "lane": "builder", "hours": 1}))
        self.assertIn("a git repository of its own", r.stdout)

    def test_shared_folder_is_linked_and_survives(self) -> None:
        p = self.project("assert open('data/big.bin').read()=='42'\nm.write_text('x = 1 # ok')\n", share=["data"])
        (p.root / ".gitignore").write_text("data/\n", encoding="utf-8")
        (p.root / "data").mkdir()
        (p.root / "data" / "big.bin").write_text("42", encoding="utf-8")
        p.add({"id": "j", "task": "t", "lane": "builder", "retries": 0})
        self.assertIn("1 done", p.run())
        self.assertEqual((p.root / "data" / "big.bin").read_text(), "42")
        self.assertEqual((self.copies(p), p.manifest()[0]["files"]), ([], ["src/m.py"]))

    def test_stronger_agent_takes_over_after_a_failure(self) -> None:
        use = "print(json.dumps({'result':'','usage':{'input_tokens':100,'cache_read_input_tokens':900,'output_tokens':10},'total_cost_usd':0.5}))\n"
        p = self.project("m.write_text('x = 2' if sys.argv[1]=='small' else 'x = 1 # fixed')\n" + use,
                         agents={"small": "python agent.py small", "big": "python agent.py big"},
                         lanes=[{"id": "builder", "job": "src", "writes": ["src"], "agent": ["small", "big"]}])
        p.add({"id": "j", "task": "t", "lane": "builder", "retries": 2})
        self.assertIn("1 done", p.run())
        retry = (p.root / "runs" / "jobs" / "j" / "a2.brief.md").read_text(encoding="utf-8")
        self.assertTrue("x changed" in retry and "refused" not in retry and '"usage"' not in retry, retry)
        self.assertEqual([(r["agent"], r["ok"]) for r in p.manifest()], [("small", False), ("big", True)])
        team = p("run_queue", "team")[1]
        self.assertIn("big in builder: 1/1 passed", team)
        self.assertIn("small in builder: 0/1 passed, in total", team)
        self.assertIn("1000 in and 10 out tokens, $0.50", team)
        self.assertIn("agent 'huge' is not in agents", p.add({"id": "k", "task": "t", "lane": "builder", "agent": "huge"})[1])

    def test_best_of_several_is_merged(self) -> None:
        source = ("n=os.environ['JOB_ID'][-1]\nm.write_text({'1':'x = 1 # 30','2':'x = 2 # 99','3':'x = 1 # 50','4':'x = 1 # 40'}[n])\n"
                  "time.sleep(.5)\n")
        p = self.project(source)
        (p.root / "score.py").write_text("print('score', open('src/m.py').read().split()[-1])\n", encoding="utf-8")
        race = {"id": "race", "task": "t", "lane": "builder", "best_of": 4, "score": "python score.py", "better": "high", "retries": 0}
        self.assertEqual(p.add(race, {"id": "next", "run": "python score.py", "needs": ["race"]})[0], 0)
        p.run()
        self.assertEqual((p.root / "src" / "m.py").read_text(), "x = 1 # 50")  # 99 fails the check, so it cannot win
        rows = {r["run_id"]: r for r in p.manifest()}
        self.assertEqual((rows["race/a1"]["picked"], rows["race/a1"]["score"], rows["next/a1"]["ok"]), ("race-3", 50.0, True))
        starts = [rows[f"race-{i}/a1"]["start"] for i in range(1, 5)]
        self.assertLess(max(starts) - min(starts), 2.0)
        self.assertIn("best_of (2 to 16) needs", p.add({**race, "id": "r2", "score": ""})[1])

    def test_planner_adds_the_next_batch(self) -> None:
        source = ("seen=os.path.join(os.environ['PROJECT_ROOT'],'seen')\n"
                  "if 'loss=0.5' in b: print('DONE')\n"
                  "elif 'plan refused' not in b: print('{\"id\": \"first\", \"run\": \"echo 1\"}')\n"
                  "else:\n    print('Next:'); print(json.dumps({'id':'try','run':'python work.py','hours':.05}))\n"
                  "    print(json.dumps({'id':'plan-2','task':'go on','plans':True,'hours':.05,'after':['try'],'show':'python harness/run_queue.py results loss'}))\n")
        p = self.project(source, plan_runs=["python work.py", "echo"])
        (p.root / "work.py").write_text("import os,time\ntime.sleep(2)\nopen(os.environ['JOB_DIR']+'/result.json','w').write('{\"loss\": 0.5}')\n", encoding="utf-8")
        self.assertEqual(p.add({"id": "plan-1", "task": "Reach loss 0.5", "plans": True})[0], 0)
        self.assertIn("3 done", p.run())
        rows = p.manifest()
        self.assertEqual([(r["run_id"], r["ok"]) for r in rows], [("plan-1/a1", False), ("plan-1/a2", True), ("try/a1", True), ("plan-2/a1", True)])
        self.assertIn("plan refused: first: needs hours", rows[0]["why"])

    def test_planner_sees_what_failed(self) -> None:
        p = self.project("print('DONE' if 'unrecognized arguments: --seed' in b else 'no plan')\n", plan_runs=[])
        (p.root / "work.py").write_text("raise SystemExit('work.py: error: unrecognized arguments: --seed 3')", encoding="utf-8")
        p.add({"id": "exp", "run": "python work.py --seed 3", "retries": 0}, {"id": "plan", "task": "go on", "plans": True, "after": ["exp"], "retries": 0})
        self.assertIn("1 done, 1 failed", p.run())

    def test_plan_size_and_agent_limits(self) -> None:
        p = self.project("time.sleep(.4)\nif 'next jobs' in b: print(json.dumps({'id':'s','run':'echo {n}','hours':1,'sweep':{'n':list(range(9))}}))\n"
                         "else:\n    d='docs' if 'project: docs' in b else 'src'; os.makedirs(d,exist_ok=True); open(d+'/n','w').close()\n",
                         limits={"parallel": 4, "agents": 1, "agent_runs": 9, "plan_jobs": 8}, lanes=TWO_LANES, why_split="separate", plan_runs=[])
        p.add({"id": "plan", "task": "t", "plans": True, "retries": 0}, {"id": "a", "task": "t", "lane": "builder"}, {"id": "b", "task": "t", "lane": "docs"})
        self.assertIn("9 jobs planned; limits.plan_jobs is 8", p.run())
        self.assertIn("at most 8 jobs", (p.root / "runs" / "jobs" / "plan" / "a1.brief.md").read_text(encoding="utf-8"))
        spans = sorted((r["start"], r["start"] + r["seconds"]) for r in p.manifest())
        self.assertTrue(all(b[0] >= a[1] - 0.05 for a, b in zip(spans, spans[1:])), spans)

    def test_broken_agent_stops_before_it_burns_the_queue(self) -> None:
        p = self.project("print('Login expired'); sys.exit(0 if 'quiet' in b else 1)\n", limits={"parallel": 1, "agent_runs": 20})
        p.add(*[{"id": f"t{i}", "task": "quiet" if i == 0 else "t", "lane": "builder"} for i in range(4)], {"id": "exp", "run": "echo 1"})
        (p.root / "src" / "m.py").write_text("x = 2", encoding="utf-8")
        out = p.run()
        self.assertIn("1 done, 3 waiting, 1 failed", out)
        self.assertIn("agent default failed 3 times in a row without changing anything", out)
        self.assertIn("changed nothing; it said: Login expired", out)
        self.assertEqual(sum("agent" in r for r in p.manifest()), 3)
        (p.root / "agent.py").write_text("open('src/m.py','w').write('x = 1 # '+__import__('os').environ['JOB_ID'])\n", encoding="utf-8")
        self.assertIn("4 done, 1 failed", p.run())  # after a repair the waiting tasks go on

    def test_code_changes_between_runs_are_visible(self) -> None:
        p = self.project("")
        p.add({"id": "a", "run": f"{PY} -c \"import os;os.makedirs('src/__pycache__')\""}, {"id": "b", "run": "echo 2", "needs": ["a"]})
        p.run()
        (p.root / "src" / "__pycache__" / "m.pyc").write_text("1", encoding="utf-8")
        p.add({"id": "b2", "run": "echo 4"})
        p.run()
        (p.root / "src" / "m.py").write_text("x = 1 # new", encoding="utf-8")
        p.add({"id": "c", "run": "echo 3"})
        p.run()
        versions = {r["run_id"]: r["code"] for r in p.manifest()}
        self.assertEqual({versions["a/a1"], versions["b/a1"]}, {versions["b2/a1"]})
        self.assertNotEqual(versions["a/a1"], versions["c/a1"])


class SweepTests(unittest.TestCase):
    def test_grid_pack_and_random(self) -> None:
        row = {"id": "s", "run": "t --lr {lr} --seed {seed} {keep}", "sweep": {"lr": [0.1, 0.2], "seed": [0, 1, 2]}}
        jobs = sweep.expand(row)
        self.assertEqual((len(jobs), jobs[0]["id"], jobs[5]["run"]), (6, "s-1", "t --lr 0.2 --seed 2 {keep}"))
        packed = sweep.expand({**row, "run": "t {configs}", "pack": 4})
        self.assertEqual([(j["run"], len(j["params"])) for j in packed], [("t runs/jobs/s-1/params.json", 4), ("t runs/jobs/s-2/params.json", 2)])
        self.check_ranges("random")

    @unittest.skipUnless(HAS_SCIPY, "needs scipy")
    def test_space_filling(self) -> None:
        for sampler in ("sobol", "lhs"):
            self.check_ranges(sampler)

    def check_ranges(self, sampler: str) -> None:
        row = {"id": "s", "run": "{lr}{n}{d}{seed}", "samples": 64, "sampler": sampler,
               "sweep": {"lr": {"log": [1e-5, 1e-1]}, "n": {"int": [2, 4]}, "d": {"range": [0, 1]}, "seed": [0, 1]}}
        self.assertEqual(sweep.problems(row), [])
        params = [j["params"][0] for j in sweep.expand(row)]
        self.assertEqual(len(params), 128)
        self.assertEqual({p["n"] for p in params}, {2, 3, 4})
        self.assertTrue(all(1e-5 <= p["lr"] <= 1e-1 and 0 <= p["d"] <= 1 for p in params))
        self.assertTrue(40 <= sum(p["lr"] < 1e-3 for p in params) <= 88)
        self.assertEqual(params, [j["params"][0] for j in sweep.expand(row)])

    def test_problems(self) -> None:
        cases = {"needs samples": {"sweep": {"a": {"range": [0, 1]}}}, "use a list": {"sweep": {"a": {"range": [1, 0]}}},
                 "sampler must": {"sweep": {"a": [1]}, "sampler": "x"}, "must read {configs}": {"sweep": {"a": [1]}, "pack": 4},
                 "one of range, log, int": {"sweep": {"a": {"log": [0, 1]}}, "samples": 2}}
        for expected, edit in cases.items():
            with self.subTest(expected):
                self.assertIn(expected, " ".join(sweep.problems({"id": "s", "run": "{a}", **edit})))


    def test_expects_travels_with_a_sweep(self) -> None:
        row = {"id": "s", "run": "t {seed}", "sweep": {"seed": [0, 1]}, "expects": {"metric": "loss"}}
        self.assertEqual([j["expects"] for j in sweep.expand(row)], [{"metric": "loss"}] * 2)


class PlacementTests(unittest.TestCase):
    GPUS = {0: {"total": 24.0, "used": 0.5, "load": 0}, 1: {"total": 24.0, "used": 0.5, "load": 0}}

    def spot(self, job: dict, placed: dict[str, dict] | None = None, tries: dict[str, list] | None = None, gpus: dict | None = None,
             have: dict | None = None, others: dict[str, dict] | None = None) -> tuple[list[int] | None, object]:
        jobs = {"j": {"id": "j", "group": "g", "gpus": 1, **job}, **(others or {})}
        for n in placed or {}:
            jobs.setdefault(n, {"id": n, "group": "g"})
        groups: dict[str, list[str]] = {}
        for n, j in jobs.items():
            groups.setdefault(j["group"], []).append(n)
        config = {"resources": {"gpus": [0, 1], "cpus": 8, **(have or {})}, "limits": {"parallel": 9, "agent_runs": 9}}
        place, why = devices.place(jobs["j"], placed or {}, jobs, {n: [] for n in jobs} | (tries or {}), groups, config, gpus or self.GPUS)
        return (place["gpus"], place["gb"]) if place else (None, why)

    def test_options(self) -> None:
        alone, other, six = {"gpus": [0], "gb": None}, {"gpus": [1], "gb": None}, {"gpus": [0], "gb": 6.0}
        four = {"a": [{"ok": True, "peak_gb": 4.0}]}
        cases = [
            ("exclusive takes a free GPU", self.spot({}, {"a": alone}), ([1], None)),
            ("exclusive avoids a shared GPU", self.spot({}, {"a": six, "b": {"gpus": [1], "gb": 1.0}}), (None, "waits for a free GPU")),
            ("shared spreads to the emptier GPU", self.spot({"gpu_gb": 6}, {"a": six}), ([1], 6.0)),
            ("shared joins a GPU with room", self.spot({"gpu_gb": 6}, {"a": six, "b": other}), ([0], 6.0)),
            ("shared fills a GPU only to its memory", self.spot({"gpu_gb": 19}, {"a": six, "b": {"gpus": [1], "gb": 6.0}}), (None, "needs 19.0 GB on a GPU")),
            ("shared never joins a job that runs alone", self.spot({"gpu_gb": 1}, {"a": alone, "b": other}), (None, "waits for a free GPU")),
            ("two GPUs", self.spot({"gpus": 2}), ([0, 1], None)),
            ("two GPUs wait when one is busy", self.spot({"gpus": 2}, {"a": alone}), (None, "waits for a free GPU")),
            ("only listed GPUs are used", self.spot({}, {"a": other}, have={"gpus": [1]}), (None, "waits for a free GPU")),
            ("auto measures first, alone", self.spot({"gpu_gb": "auto"}), ([0], None)),
            ("auto waits for that measurement", self.spot({"gpu_gb": "auto"}, {"a": alone}), (None, "waits while the first run measures its memory")),
            ("auto packs by the measured peak", self.spot({"gpu_gb": "auto"}, {"b": six}, four, others={"a": {"id": "a", "group": "g"}}), ([1], 4.9)),
            ("after running out of memory it runs alone", self.spot({"gpu_gb": 6}, {"a": six}, {"j": [{"ok": False, "oom": True}]}), ([1], None)),
            ("CPU cores are counted", self.spot({"gpus": 0, "cpus": 6}, {"a": {"gpus": [], "gb": None}}, others={"a": {"id": "a", "group": "x", "cpus": 4}}),
             (None, "needs 6 of 8 CPU cores")),
        ]
        for name, got, want in cases:
            with self.subTest(name):
                self.assertEqual(got, want)
        busy = {g: {"total": 24.0, "used": 20.0, "load": 90} for g in (0, 1)}
        self.assertIn("in use by other programs", self.spot({}, gpus=busy)[1])
        self.assertIn("needs 6.0 GB", self.spot({"gpu_gb": 6}, gpus=busy)[1])

    def test_one_agent_per_lane(self) -> None:
        job, other = {"gpus": 0, "task": "x", "lane": "a"}, {"id": "o", "group": "x", "task": "y", "lane": "a"}
        self.assertEqual(self.spot(job, {"o": {"gpus": [], "gb": None}}, others={"o": other}), (None, "lane a is busy"))
        race = {"r1": {"id": "r1", "group": "r", "task": "y", "lane": "a", "candidate": True}, "r": {"id": "r", "group": "r", "lane": "a", "pick": ["r1"]}}
        self.assertEqual(self.spot(job, others=race), ([], None))  # not started yet
        self.assertEqual(self.spot(job, tries={"r1": [{"ok": True}]}, others=race), (None, "lane a is busy"))  # its winner is not merged yet

    def test_broken_agent(self) -> None:
        jobs, empty = {"a": {"id": "a"}, "p": {"id": "p", "plans": True}}, {"agent": "x", "start": 5.0, "end": 6.0, "ok": False, "exit": 0, "files": []}
        for name, rows, want in (
                ("three empty failures", {"a": [empty] * 3}, True), ("two are not enough", {"a": [empty] * 2}, False),
                ("no login", {"a": [{**empty, "outage": "401 no"}]}, True), ("a busy service", {"a": [{**empty, "outage": "429 slow down"}]}, False),
                ("real work that failed", {"a": [empty, empty, {**empty, "files": ["m"]}]}, False), ("a success", {"a": [empty, empty, {**empty, "ok": True}]}, False),
                ("another agent", {"a": [empty, empty, {**empty, "agent": "y"}]}, False), ("a refused plan is work", {"p": [empty] * 3}, False),
                ("a planner that crashes", {"p": [{**empty, "exit": 1}] * 3}, True), ("lost with the machine", {"a": [{**empty, "exit": None}] * 3}, False),
                ("before this run", {"a": [{**empty, "start": 1.0}] * 3}, False)):
            with self.subTest(name):
                self.assertEqual("run again" in devices.pause("x", jobs, rows, 2.0), want)

    def test_busy_service_is_tried_again_ever_later(self) -> None:
        jobs, busy = {"a": {"id": "a"}}, {"agent": "x", "start": 5.0, "end": 100.0, "ok": False, "exit": 1, "files": [], "outage": "529 overloaded", "usage": {}}
        for n, wait in ((1, 60), (2, 120), (4, 480), (9, 1800)):
            with mock.patch.object(devices.time, "time", return_value=100.0 + wait - 1):
                self.assertIn(devices.LATER, devices.pause("x", jobs, {"a": [busy] * n}, 0))
            with mock.patch.object(devices.time, "time", return_value=100.0 + wait + 1):
                self.assertEqual(devices.pause("x", jobs, {"a": [busy] * n}, 0), "")
        self.assertEqual(devices.agent_runs({"a": [busy, {**busy, "usage": {"output_tokens": 9}}, {"agent": "x"}, {"exit": 0}]}), 2)

    def test_environment(self) -> None:
        env = devices.environment({"cpus": 4}, {"gpus": [1], "gb": 6.0}, {})
        self.assertEqual((env["CUDA_VISIBLE_DEVICES"], env["OMP_NUM_THREADS"], env["JOB_GPU_GB"]), ("1", "4", "6.0"))
        self.assertEqual(devices.environment({}, {"gpus": [], "gb": None}, {"resources": {"gpus": [0]}}), {"CUDA_VISIBLE_DEVICES": "-1"})


    def test_cpu_only_overrides_what_harness_declares(self) -> None:
        for config in ({}, {"resources": {"gpus": [0]}}):
            self.assertEqual(devices.environment({"cpu_only": True}, {"gpus": [], "gb": None}, config), {"CUDA_VISIBLE_DEVICES": "-1"})
        self.assertEqual(devices.environment({}, {"gpus": [], "gb": None}, {}), {})  # undeclared: the parent or an outside scheduler decides


class VerifyTests(Base):
    CHECKS = [{"id": "fast", "stage": 1, "run": "python -c \"print(1)\"", "inputs": ["src"]},
              {"id": "also", "stage": 1, "run": "python -c \"print(1)\"", "inputs": ["src"]},
              {"id": "late", "stage": 2, "run": "python -c \"import src.m as m; assert m.x == 1, 'x changed'\"", "inputs": ["src"]},
              {"id": "review", "stage": 3, "ask": "Is it right?", "by": "r", "inputs": ["src"]}]

    def test_stages_cache_and_reviews(self) -> None:
        p = Project(self.folder(), checks=self.CHECKS, reviewers={"r": "python reviewer.py"})
        (p.root / "reviewer.py").write_text(
            "import sys\nb = sys.stdin.read()\nassert 'src/m.py' in b\n"
            "print('VERDICT: ' + ('fail' if 'BAD' in open('src/m.py').read() else 'pass'))\nprint('src/m.py:1 note')\n", encoding="utf-8")
        code, out = p("verify")
        self.assertEqual(code, 3, out)
        self.assertIn("verify: 3 ok\nreview needed: review", out)
        self.assertEqual(p("verify", "--no-review"), (0, "verify: 3 ok (3 unchanged, not rerun)\n"))
        self.assertEqual(p("verify", "--review")[0], 0)
        self.assertEqual(p("verify"), (0, "verify: 4 ok (3 unchanged, not rerun)\n"))
        (p.root / "src" / "m.py").write_text("x = 1  # BAD\n", encoding="utf-8")
        self.assertEqual(p("verify")[0], 3)
        code, out = p("verify", "--review")
        self.assertEqual((code, "review review FAILED by r" in out, "src/m.py:1 note" in out), (1, True, True), out)
        (p.root / "reviewer.py").write_text("print('VERDICT: pass')\nprint('VERDICT: fail')\n", encoding="utf-8")
        (p.root / "src" / "m.py").write_text("x = 1  # other\n", encoding="utf-8")
        self.assertEqual(p("verify", "--review")[0], 3)
        (p.root / "src" / "m.py").write_text("x = 2\n", encoding="utf-8")
        code, out = p("verify", "--review")
        self.assertEqual(code, 1)
        self.assertIn("1 failed, 1 later not run", out)
        self.assertIn("AssertionError: x changed", out)

    def test_checks_of_one_stage_run_side_by_side(self) -> None:
        meet = "python meet.py {0} {1}"
        p = Project(self.folder(), checks=[{"id": a, "stage": 1, "run": meet.format(a, b)} for a, b in (("one", "two"), ("two", "one"))])
        (p.root / "meet.py").write_text("import os,sys,time\nopen(sys.argv[1] + '.seen', 'w').close()\nt = time.time()\n"
                                        "while not os.path.exists(sys.argv[2] + '.seen'):\n    time.sleep(.05)\n    assert time.time() - t < 20\n", encoding="utf-8")
        self.assertEqual(p("verify"), (0, "verify: 2 ok\n"))

    def test_time_limits_end_everything(self) -> None:
        slow = "import os,sys,time\nname='beat-'+sys.argv[1]\nif len(sys.argv)>2:\n    import subprocess;subprocess.run([sys.executable,'slow.py',sys.argv[1]])\nwhile True:\n    open(name,'w').write(str(time.time())); time.sleep(.05)\n"
        p = Project(self.folder(), reviewers={"r": "python slow.py review child"}, checks=[
            {"id": "ask", "stage": 2, "ask": "ok?", "by": "r", "inputs": ["src"], "minutes": 0.03}, {"id": "late", "stage": 1, "run": "python -c 0"}])
        (p.root / "slow.py").write_text(slow, encoding="utf-8")
        self.assertIn("review needed: ask", p("verify", "--review")[1])
        p.save("harness.json", {**json.loads((p.root / "harness.json").read_text(encoding="utf-8")), "checks": [
            {"id": "never", "stage": 3, "run": "python -c 0"}, {"id": "slow", "stage": 1, "run": "python slow.py check child", "minutes": 0.03}]})
        out = p("verify")[1]
        self.assertIn("slow FAILED (exit time limit", out)
        self.assertIn("1 later not run", out)  # the cheaper stage goes first, whatever the order in the file
        time.sleep(0.3)
        before = [(p.root / f"beat-{n}").read_text() for n in ("review", "check")]
        time.sleep(0.5)
        self.assertEqual([(p.root / f"beat-{n}").read_text() for n in ("review", "check")], before)

    def test_verdict_must_match_what_was_shown(self) -> None:
        p = Project(self.folder(), checks=self.CHECKS[2:])
        key = p("verify")[1].split("--verdict ")[1].split()[0]
        self.assertEqual(p("verify", "--verdict", key, "pass", "--by", "builder")[0], 2)
        (p.root / "src" / "n.py").write_text("", encoding="utf-8")
        self.assertIn("files changed", p("verify", "--verdict", key, "pass", "--by", "me")[1])
        (p.root / "src" / "n.py").unlink()
        self.assertEqual(p("verify", "--verdict", key, "pass", "--by", "me")[0], 0)
        self.assertEqual(p("verify")[0], 0)

    def test_saving_survives_a_reader(self) -> None:
        path = self.folder() / "a.json"
        path.write_text("1", encoding="utf-8")
        reader = path.open()
        threading.Timer(0.4, reader.close).start()
        verify.save(path, 2)
        self.assertEqual(path.read_text(encoding="utf-8"), "2")

    def test_digest_keeps_the_order(self) -> None:
        log = 'Traceback (most recent call last):\n  File "<string>", line 1, in <module>\nValueError: boom\n'
        self.assertEqual(verify.digest(log, 4)[-1], "ValueError: boom")

    def test_digest_is_short(self) -> None:
        log = "\n".join(f"progress {i}" for i in range(5000)) + "\nTraceback (most recent call last):\n  File \"a.py\", line 3\nValueError: boom\n"
        self.assertLessEqual(len(verify.digest(log)), 12)
        self.assertIn("ValueError: boom", verify.digest(log))

    def test_agent_output(self) -> None:
        self.assertEqual(verify.agent_reply('{"type":"result","is_error":true,"errors":["Reached maximum budget ($1)"]}')[0], "Reached maximum budget ($1)")
        self.assertEqual(verify.agent_reply('noise\n{"result":"hi","usage":{"output_tokens":2,"x":"y"}}'), ("hi", {"output_tokens": 2}, ""))
        self.assertEqual(verify.agent_reply("plain"), ("plain", {}, ""))

    def test_service_failures_are_told_apart_from_the_task(self) -> None:
        def claude(status: int | None, text: str, reason: str = "api_error") -> str:
            return json.dumps({"type": "result", "is_error": True, "terminal_reason": reason, "api_error_status": status, "result": text})
        cases = [  # texts printed by Claude Code 2.1.337 and Codex 0.174.0 on real or simulated failures
            (claude(429, "API Error: Request rejected (429) · This request would exceed your rate limit"), "busy"),
            (claude(None, "API Error: Connection refused — a firewall or proxy may be blocking it (ECONNREFUSED)"), "busy"),
            (claude(None, "Not logged in · Please run /login"), "repair"), (claude(401, "Invalid API key · Fix external API key"), "repair"),
            (claude(404, "There's an issue with the selected model (x). It may not exist or you may not have access to it."), "repair"),
            (claude(400, "prompt is too long"), ""), (claude(None, "Reached maximum budget ($1)", "budget_exhausted"), ""),
            ('{"type":"error","message":"Reconnecting... 5/5"}\n{"type":"turn.failed","error":{"message":"unexpected status 401 Unauthorized: Missing bearer or basic '
             'authentication in header, url: https://api.openai.com/v1/responses, cf-ray: a6908fc108b95e9c-ICN"}}', "repair"),
            ('{"type":"turn.failed","error":{"message":"The \'x\' model is not supported when using Codex with a ChatGPT account."}}', "repair"),
        ]
        for text, want in cases:
            with self.subTest(text):
                trouble = verify.agent_reply(text)[2]
                self.assertEqual("" if not trouble else "busy" if devices.BUSY.search(trouble) else "repair", want)


class LeanTests(Base):
    CLAIM = {"id": "c", "text": "sizes add", "status": "supported", "theorem": "total_append"}

    def check(self, *axioms: str, problem: str = "", build: int = 0, kernel: int = 0, proof: str | None = None, **claim: object) -> tuple[int, str]:
        """The Python half of the check against a stand-in for Lean."""
        p = Project(self.folder(), "--lean")
        row = json.dumps({"name": "total_append", "problem": problem, "axioms": axioms})
        p.tool("lake", f"import sys\nif sys.argv[1] == 'build':\n    print('trace: long'); sys.exit({build})\n"
                       f"if 'leanchecker' in sys.argv:\n    sys.exit({kernel})\n"
                       f"assert sys.argv[-2:] == ['Proof,Spec', 'total_append'], sys.argv\nprint({row!r})\n")
        p.save("claims.json", {"claims": [{**self.CLAIM, **claim}]})
        if proof:
            (p.root / "formal" / "Proof.lean").write_text(proof, encoding="utf-8")
        return p("lean_check")

    def test_results(self) -> None:
        self.assertEqual(self.check("propext", "Quot.sound"), (0, "1 theorem(s) proved as stated\n"))
        self.assertIn("rests on 'Spec.big'", self.check("propext", "Spec.big")[1])
        self.assertEqual(self.check("propext", "Spec.big", axioms=["Spec.big"])[0], 0)
        self.assertIn("total_append: does not match", self.check(problem="does not match")[1])
        self.assertIn("the kernel rejects", self.check(kernel=1)[1])
        out = self.check(build=1)[1]
        self.assertTrue("lake build failed" in out and "trace" not in out, out)
        self.assertIn("'sorry' is not allowed", self.check(proof="theorem x : 1 = 2 := by sorry")[1])

    @unittest.skipUnless(shutil.which("lake"), "needs Lean")
    def test_real_lean(self) -> None:
        p = Project(self.folder(), "--lean")
        spec, proof, defs = (p.root / "formal" / n for n in ("Spec.lean", "Proof.lean", "Proof/Defs.lean"))
        locked, honest = spec.read_text(encoding="utf-8"), proof.read_text(encoding="utf-8")
        defs.parent.mkdir()
        fake = "namespace Proof\ntheorem total_append : True := trivial\nend Proof\n"
        skip = ("import Lean\nimport Spec\nopen Lean Elab\nset_option debug.skipKernelTC true\ntheorem Proof.total_append : Spec.total_append := by\n"
                "  run_tac do (← Tactic.getMainGoal).assign (.const ``True.intro [])\n")
        cases = [
            ("honest", honest, locked, "1 theorem(s) proved as stated"),
            ("wrong", "import Spec\ntheorem Proof.total_append : Spec.total_append := by intro a b; rfl\n", locked, "lake build failed"),
            ("proves something else", "import Spec\n" + fake, locked, "does not match its locked statement"),
            ("renames the statement", 'import Spec\nnotation "Spec.total_append" => True\n' + fake, locked, "does not match its locked statement"),
            ("leans on an axiom", "import Spec\ntheorem Proof.total_append : Spec.total_append := Spec.cheat\n",
             locked.replace("end Spec", "axiom cheat : total_append\nend Spec"), "rests on 'Spec.cheat'"),
            ("statement outside the locked file", "import Spec\ndef Spec.total_append : Prop := True\ntheorem Proof.total_append : Spec.total_append := trivial\n",
             "def x := 1\n", "is not in the locked Spec.lean"),
            ("locked file uses an open one", honest, "import Proof.Defs\n" + locked, "imports Proof.Defs, which is not locked"),
            ("skips the kernel", skip, locked, "is not allowed"),
        ]
        p.save("claims.json", {"claims": [self.CLAIM]})
        defs.write_text("def unlocked := 1\n", encoding="utf-8")
        for name, body, statement, expected in cases:
            with self.subTest(name):
                proof.write_text(body, encoding="utf-8")
                spec.write_text(statement, encoding="utf-8")
                code, out = p("lean_check")
                self.assertEqual((code == 0, expected in out), (name == "honest", True), out)
        with self.subTest("the kernel check alone stops it"):
            spec.write_text(locked, encoding="utf-8")
            proof.write_text(skip, encoding="utf-8")
            script = p.root / "harness" / "lean_check.py"
            script.write_text(script.read_text(encoding="utf-8").replace('TEXT.sub(" ", source)', '""'), encoding="utf-8")
            self.assertIn("the kernel rejects the compiled files", p("lean_check")[1])

    def test_missing_lean_is_reported_not_passed(self) -> None:
        p = Project(self.folder(), "--lean")
        p.save("claims.json", {"claims": [self.CLAIM]})
        p.env["PATH"] = str(p.root)
        code, out = p("lean_check")
        self.assertEqual((code, "nothing was proved" in out), (1, True), out)

    def test_screen(self) -> None:
        self.assertEqual(lean_check.escapes('-- no sorry\n/- macro -/ theorem t : "axiom" = "axiom" := rfl', False), [])
        for body in ("axiom a : False", "by native_decide", "macro \"x\" : tactic => `(tactic| rfl)", "set_option debug.skipKernelTC true",
                     'def r := r"\\"; axiom b : False; def q := ""', "by run_tac x", "simproc a (b) := c",
                     'def a := "--"; axiom b : False', "def q := '\"'; axiom b : False"):
            self.assertTrue(lean_check.escapes(body, False), body)
        self.assertEqual(lean_check.escapes("axiom big : True", True), [])

    def test_nothing_to_prove(self) -> None:
        self.assertEqual(Project(self.folder())("lean_check"), (0, "no claim names a theorem\n"))


@unittest.skipUnless(HAS_SCIPY, "needs numpy and scipy")
class CompareTests(Base):
    SPEC = {"metric": "loss", "better": "low", "arm": "arm", "baseline": "base", "pair": ["seed"], "winner": "good"}

    def runs(self, seeds: int, gain: float = 0.2, junk: int = 5) -> list[dict]:
        import numpy as np
        rng = np.random.default_rng(3)
        shared, arms = rng.normal(1, 0.5, seeds), {"base": 0.0, "good": gain} | {f"junk{i}": 0.0 for i in range(junk)}
        return [{"ok": True, "results": [{"arm": a, "seed": s, "loss": float(shared[s] - g + rng.normal(0, 0.05))}]}
                for a, g in arms.items() for s in range(seeds)]

    def claim(self, runs: list[dict]) -> str:
        return "\n".join(compare.claim_problems([{"id": "c", "compare": self.SPEC}], runs))

    def test_real_gain_is_confirmed_and_junk_is_not(self) -> None:
        arms, _ = compare.judge(self.runs(10), self.SPEC)
        self.assertEqual(arms["good"]["missing"], [])
        self.assertTrue(all(arms[a]["missing"] for a in arms if a != "good"))
        self.assertEqual(self.claim(self.runs(10)), "")

    def test_weak_evidence_is_refused(self) -> None:
        self.assertIn("3 pairs cannot show", self.claim(self.runs(3)))
        self.assertIn("not confirmed", self.claim(self.runs(10, gain=0.0)))
        broken = {"ok": True, "results": [{"arm": "junk0", "seed": 0, "loss": float("nan")}]}
        self.assertIn("no finite loss", self.claim([*self.runs(10, gain=0.0), broken]))
        self.assertIn("fewer than 2 pairs", self.claim(self.runs(1)))
        self.assertIn("need finished runs", self.claim([]))
        self.assertIn("need finished runs", self.claim([{**r, "ok": False} for r in self.runs(10)]))

    def test_mixed_code_versions_are_noted(self) -> None:
        for versions, expected in ((1, []), (2, ["claim c: these runs used 2 versions of the code; rerun the older ones if the change matters"])):
            remarks: list[str] = []
            runs = [{**r, "code": str(i % versions)} for i, r in enumerate(self.runs(10))]
            self.assertEqual((compare.claim_problems([{"id": "c", "compare": self.SPEC}], runs, remarks), remarks), ([], expected))

    def test_worse_arm_never_wins(self) -> None:
        arms, _ = compare.judge(self.runs(10, gain=-0.5), self.SPEC)
        self.assertEqual(len(arms["good"]["missing"]), 4)

    def test_more_arms_need_stronger_evidence(self) -> None:
        import numpy as np
        from scipy import stats
        gain = np.random.default_rng(5).normal(0, 1, (30, 10))
        gain[0] += 0.9
        alone, many = compare.tests(gain[:1], 0.05), compare.tests(gain, 0.05)
        self.assertLess(alone["flip"][0], 0.05)
        self.assertGreater(many["flip"][0], 3 * alone["flip"][0])
        raw = np.sort(stats.ttest_1samp(gain, 0, axis=1).pvalue)
        self.assertAlmostEqual(many["t"].min(), min(1, raw[0] * 30))

    def test_one_lucky_seed_does_not_decide(self) -> None:
        rows = [{"ok": True, "results": [{"arm": a, "seed": s, "loss": 1.0 if a == "base" else -8.0 if s == 0 else 1.1}]}
                for a in ("base", "good") for s in range(8)]
        self.assertIn("no single pair decides", self.claim(rows))

    def test_exact_flip_matches_scipy(self) -> None:
        import numpy as np
        from scipy import stats
        gain = np.random.default_rng(0).normal(0.5, 1, (1, 9))
        want = stats.permutation_test((gain[0],), lambda x, axis: np.abs(x.mean(axis)), permutation_type="samples",
                                      vectorized=True, n_resamples=np.inf, alternative="greater").pvalue
        self.assertAlmostEqual(compare.tests(gain, 0.05)["flip"][0], want)

    def test_claims_through_the_queue(self) -> None:
        p = Project(self.folder(), limits={"parallel": 8})
        (p.root / "train.py").write_text(
            "import sys,os,json,random\na, s = sys.argv[1], int(sys.argv[2])\nrandom.seed(s)\nb = random.random()\nrandom.seed(a + str(s))\n"
            "loss = b - (.5 if a == 'good' else 0) + random.gauss(0, .05)\n"
            "json.dump({'loss': loss}, open(os.environ['JOB_DIR'] + '/result.json', 'w'))\n", encoding="utf-8")
        p.add({"id": "s", "run": "python train.py {arm} {seed}", "sweep": {"arm": ["base", "good"], "seed": list(range(7))}})
        self.assertIn("14 done", p.run())
        self.assertIn("all 4 checks agree", p("compare", "--metric", "loss", "--arm", "arm", "--baseline", "base")[1])
        p.save("claims.json", {"claims": [{"id": "c", "status": "supported", "compare": self.SPEC}]})
        self.assertEqual(p("compare", "--claims"), (0, "1 comparison claim(s) confirmed\n"))


@unittest.skipUnless(HAS_SCIPY, "needs numpy and scipy")
class CompareRepeatTests(unittest.TestCase):
    SPEC = {"metric": "loss", "better": "high", "arm": "arm", "baseline": "A", "pair": ["seed"], "winner": "B"}

    def grid(self, nan: tuple[str, int] | None = None, extra: list[dict] | None = None) -> list[dict]:
        rows = [{"ok": True, "run_id": f"{a}-{s}", "start": 10.0 + s, "results": [{"arm": a, "seed": s, "loss": float("nan") if (a, s) == nan else 0.1 if a == "A" else 0.3}]}
                for a in "ABCDE" for s in range(3)]
        return rows + (extra or [])

    def again(self, start: float) -> dict:
        return {"ok": True, "run_id": "B-1-again", "start": start, "results": [{"arm": "B", "seed": 1, "loss": 0.9}]}

    def gains(self, runs: list[dict], spec: dict, only: list | None = None) -> dict:
        found = compare.analysis(compare.collect(runs, spec), spec, only)
        return {a: [round(float(x), 6) for x in g] for a, g in found["gains"].items()}

    def test_repeats_are_never_averaged_silently(self) -> None:
        runs = self.grid(extra=[self.again(99.0)])
        _, notes = compare.judge(runs, self.SPEC)
        self.assertTrue(any("B, seed=1: 2 values (runs B-1, B-1-again)" in n and '"repeats"' in n for n in notes), notes)
        found = "\n".join(compare.claim_problems([{"id": "c", "compare": self.SPEC}], runs))
        self.assertIn("not confirmed", found)
        self.assertIn("set \"repeats\"", found)
        self.assertEqual(self.gains(runs, self.SPEC)["B"], [0.2, 0.5, 0.2])  # today's numbers, with the note

    def test_repeats_choice(self) -> None:
        runs = self.grid(extra=[self.again(99.0)])
        for mode, middle in (("mean", 0.5), ("first", 0.2), ("last", 0.8)):
            with self.subTest(mode):
                spec = {**self.SPEC, "repeats": mode}
                self.assertEqual(self.gains(runs, spec)["B"], [0.2, middle, 0.2])
                self.assertFalse([n for n in compare.judge(runs, spec)[1] if "repeated" in n])
                self.assertFalse([m for m in compare.judge(runs, spec)[0]["B"]["missing"] if "repeats" in m])
        early = self.grid(extra=[self.again(1.0)])  # later in the file but earlier in time
        self.assertEqual(self.gains(early, {**self.SPEC, "repeats": "first"})["B"], [0.2, 0.8, 0.2])
        with self.assertRaises(ValueError):
            compare.judge(runs, {**self.SPEC, "repeats": "median"})

    def test_mean_equals_the_old_numbers(self) -> None:
        import numpy as np
        rng = np.random.default_rng(1)
        runs = [{"ok": True, "results": [{"arm": a, "seed": s, "loss": float(rng.normal(g, 1))}]} for a, g in (("A", 0), ("B", 1), ("C", 0.5)) for s in range(8) for _ in range(2)]
        spec = {**self.SPEC, "winner": "B"}
        unset, mean = compare.judge(runs, spec)[0], compare.judge(runs, {**spec, "repeats": "mean"})[0]
        for arm in ("B", "C"):
            self.assertEqual({k: v for k, v in unset[arm].items() if k != "missing"}, {k: v for k, v in mean[arm].items() if k != "missing"})
        self.assertEqual(mean["B"]["missing"], [x for x in unset["B"]["missing"] if "repeats" not in x])
        self.assertTrue(any("repeats" in x for x in unset["B"]["missing"]))

    def test_primary_arms_use_their_own_pairs(self) -> None:
        runs = self.grid(nan=("E", 2))
        spec = {**self.SPEC, "primary": ["B"]}
        primary, notes = compare.judge(runs, spec)
        self.assertEqual((notes[0], len(primary["B"]["pairs"]), primary["B"]["left"]), ("1 primary arms, 3 pairs", 3, []))
        every, notes = compare.judge(runs, spec, "all")
        self.assertEqual((notes[0], len(every["B"]["pairs"]), every["B"]["left"]), ("4 arms, 2 pairs", 2, ["seed=2 (E: non-finite metric)"]))
        self.assertEqual(compare.judge(runs, {**spec, "winner": "C"})[1][0], "4 arms, 2 pairs")  # a claim about a non-primary arm uses every arm
        self.assertIn("seed=2 (E: no finished run)", compare.judge([r for r in runs if r["run_id"] != "E-2"], spec, "all")[0]["B"]["left"][0])

    def test_primary_correction_counts_primary_arms_only(self) -> None:
        runs = self.grid(nan=("E", 2))
        both = self.gains(runs, {**self.SPEC, "primary": ["B", "E"]}, ["B", "E"])
        self.assertEqual((len(both["B"]), len(both["E"])), (3, 2))
        one, two, many = (compare.judge(runs, {**self.SPEC, "primary": p, "winner": p[0]}, "primary")[0] for p in (["C"], ["C", "D"], ["B", "C", "D"]))
        self.assertLessEqual(one["C"]["t"], two["C"]["t"])
        self.assertLessEqual(two["C"]["t"], many["C"]["t"])
        ragged = compare.judge(runs, {**self.SPEC, "primary": ["B", "E"]}, "primary")[0]
        self.assertEqual((len(ragged["B"]["pairs"]), len(ragged["E"]["pairs"]), ragged["E"]["left"]), (3, 2, ["seed=2 (E: non-finite metric)"]))
        with self.assertRaises(ValueError):
            compare.judge(runs, {**self.SPEC, "primary": ["A"]})


class ScaffoldLayerTests(Base):
    def test_profiles(self) -> None:
        tmp = self.folder()
        for profile, has in (("research", True), ("ml", True), ("tool", True), ("readonly", False)):
            target = tmp / profile
            subprocess.run([sys.executable, "-B", str(REPO / "tools" / "new_project.py"), "--profile", profile, str(target)],
                           check=True, capture_output=True)
            self.assertEqual((target / "harness" / "verify.py").exists(), has, profile)
            self.assertFalse((target / "formal").exists())
            if has:
                r = subprocess.run([sys.executable, "-B", "harness/harness_lint.py"], cwd=target, capture_output=True, text=True)
                self.assertEqual(r.returncode, 1)
                self.assertEqual({line.split(": ", 1)[1] for line in r.stdout.splitlines()}, {"fill in for this project"}, r.stdout)
        self.assertIn('"evaluator"', (tmp / "research" / "harness.json").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
