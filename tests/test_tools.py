"""Sanitizer patterns and the research scaffold with its held-out gate."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))
import check_sanitized  # noqa: E402
import new_project  # noqa: E402


class SanitizerTests(unittest.TestCase):
    def kinds(self, text: str, terms: list[str] | None = None) -> set[str]:
        return {k for _, k in check_sanitized.scan_text(text, terms or [])}

    def test_detects(self) -> None:
        samples = {
            "email": "me" + "@" + "mail.org",
            "windows user path": "C:" + "\\Users\\alice\\proj",
            "data-drive path": "F:" + "/research/data",
            "ip address": "10.1.2" + ".3",
            "bearer token": "Bearer " + "a" * 24,
            "provider key": "ghp" + "_" + "A" * 30,
            "cloud object id": "1" + "Ab" * 16,
        }
        for kind, text in samples.items():
            self.assertIn(kind, self.kinds(text), kind)
        self.assertIn("private term", self.kinds("about SecretProj today", ["secretproj"]))

    def test_allows(self) -> None:
        for text in ["~/.haharness/hooks", "%USERPROFILE%\\.claude", "127.0.0.1", "user" + "@example.com",
                     "sha 3f2a9c", "C:/Program Files/Git"]:
            self.assertEqual(self.kinds(text), set(), text)

    def test_repo_is_clean(self) -> None:
        r = subprocess.run([sys.executable, "-B", str(REPO / "tools" / "check_sanitized.py"), str(REPO)],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout)


class ScaffoldTests(unittest.TestCase):
    def test_research_scaffold_and_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "proj"
            r = subprocess.run([sys.executable, "-B", str(REPO / "tools" / "new_project.py"), "--profile", "research",
                                str(target)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            for rel in ("AGENTS.md", "CLAUDE.md", "docs/target.md", "claims.json", "tools/eval_gate.py"):
                self.assertTrue((target / rel).exists(), rel)
            self.assertIn("proj", (target / "AGENTS.md").read_text(encoding="utf-8"))
            r2 = subprocess.run([sys.executable, "-B", str(REPO / "tools" / "new_project.py"), "--profile", "research",
                                 str(target)], capture_output=True, text=True)
            self.assertIn("kept existing", r2.stdout)
            gate = [sys.executable, "-B", str(target / "tools" / "eval_gate.py")]
            self.assertEqual(subprocess.run(gate + ["--check-hashes"], capture_output=True).returncode, 1)
            self.assertEqual(subprocess.run(gate + ["--write-hashes"], capture_output=True).returncode, 0)
            self.assertEqual(subprocess.run(gate + ["--check-hashes"], capture_output=True).returncode, 0)
            prereg = target / "docs" / "prereg" / "01-a.md"
            prereg.write_text("- Held-out evaluations allowed per arm: 1\n", encoding="utf-8")
            run = gate + ["--prereg", str(prereg), "--arm", "A", "--", sys.executable, "-c", "print(1)"]
            self.assertEqual(subprocess.run(run, capture_output=True, cwd=target).returncode, 0)
            self.assertEqual(subprocess.run(run, capture_output=True, cwd=target).returncode, 2)
            log = (target / "runs" / "heldout-log.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(json.loads(log[0])["arm"], "A")
            (target / "eval" / "scorer.py").write_text("x = 1\n", encoding="utf-8")
            self.assertEqual(subprocess.run(gate + ["--check-hashes"], capture_output=True).returncode, 1)

    def test_held_out_budget_cannot_be_spelled_away(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = self.scaffold(tmp, "research")
            (target / "docs" / "prereg" / "01.md").write_text("- Held-out evaluations allowed per arm: 1\n", encoding="utf-8")
            (Path(tmp) / "other.md").write_text("- Held-out evaluations allowed per arm: 9\n", encoding="utf-8")
            gate = [sys.executable, "-B", "tools/eval_gate.py"]
            subprocess.run([*gate, "--write-hashes"], capture_output=True, cwd=target, check=True)

            def score(prereg: str, arm: str) -> subprocess.CompletedProcess:
                return subprocess.run([*gate, "--prereg", prereg, "--arm", arm, "--", sys.executable, "-c", "print(1)"], capture_output=True, text=True,
                                      cwd=target, env={**os.environ, "JOB_ID": "final-a"})
            self.assertEqual(score("docs/prereg/01.md", "A").returncode, 0)
            for prereg, arm in (("./docs/prereg/01.md", "A"), (str(target / "docs" / "prereg" / "01.md"), "A"), ("docs/../docs/prereg/01.md", "A"), ("docs/prereg/01.md", " A ")):
                self.assertIn("already used its 1 test", score(prereg, arm).stderr, (prereg, arm))
            for prereg in ("docs/prereg/none.md", "../other.md"):
                self.assertIn("not found in this project", score(prereg, "B").stderr)
            killed = subprocess.Popen([*gate, "--prereg", "docs/prereg/01.md", "--arm", "C", "--", sys.executable, "-uc", "print(1); import time; time.sleep(9)"],
                                      cwd=target, stdout=subprocess.PIPE)
            killed.stdout.readline()
            killed.kill()
            killed.communicate()
            self.assertIn("already used its 1 test", score("docs/prereg/01.md", "C").stderr)  # a score that was seen counts
            log = [json.loads(line) for line in (target / "runs" / "heldout-log.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual([(r["arm"], r["event"], r["job"]) for r in log], [("A", "start", "final-a"), ("A", "end", "final-a"), ("C", "start", None)])

    def test_concurrent_held_out_calls_share_one_budget_slot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = self.scaffold(tmp, "research")
            (target / "docs" / "prereg" / "01.md").write_text("- Held-out evaluations allowed per arm: 1\n", encoding="utf-8")
            subprocess.run([sys.executable, "-B", "tools/eval_gate.py", "--write-hashes"], capture_output=True, cwd=target, check=True)
            go, work = Path(tmp) / "go", "import time; time.sleep(3)"
            wait = ("import runpy,sys,time,pathlib\nwhile not pathlib.Path(sys.argv[1]).exists(): time.sleep(0.005)\n"
                    "sys.argv = ['eval_gate.py', *sys.argv[2:]]\nrunpy.run_path('tools/eval_gate.py', run_name='__main__')")
            procs = [subprocess.Popen([sys.executable, "-B", "-c", wait, str(go), "--prereg", "docs/prereg/01.md", "--arm", "A", "--", sys.executable, "-c", work],
                                      cwd=target, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(2)]
            time.sleep(1.5)  # both are waiting at the barrier
            go.write_text("go", encoding="utf-8")
            done = [(p.wait(timeout=60), p.stderr.read()) for p in procs]
            for p in procs:
                p.stdout.close()
                p.stderr.close()
            self.assertEqual(sorted(code for code, _ in done), [0, 2], done)
            self.assertIn("already used its 1 test", next(err for code, err in done if code == 2))
            log = [json.loads(line) for line in (target / "runs" / "heldout-log.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual([(r["arm"], r["event"]) for r in log], [("A", "start"), ("A", "end")])

    def scaffold(self, tmp: str, profile: str, *flags: str) -> Path:
        target = Path(tmp) / "proj"
        subprocess.run([sys.executable, "-B", str(REPO / "tools" / "new_project.py"), "--profile", profile, *flags, str(target)], check=True, capture_output=True)
        return target

    def test_installed_agents_are_filled_in(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "harness.json"
            for installed, names in (((), []), (("codex",), ["default"]), (("claude", "codex"), ["default", "codex"])):
                config.write_text((REPO / "templates" / "project" / "research" / "harness.json").read_text(encoding="utf-8"), encoding="utf-8")
                with mock.patch("shutil.which", side_effect=lambda name: name in installed or None):
                    self.assertEqual(new_project.add_agents(config), list(installed))
                data = json.loads(config.read_text(encoding="utf-8"))
                self.assertEqual((list(data["agents"]), list(data["reviewers"])), (names, ["reviewer"] * bool(installed)))

    def test_update_replaces_only_the_scripts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = self.scaffold(tmp, "tool")
            update = [sys.executable, "-B", str(REPO / "tools" / "new_project.py"), "--update", str(target)]
            self.assertEqual(subprocess.run(update, capture_output=True, text=True).stdout, "already up to date\n")
            for rel in ("harness/verify.py", "harness.json"):
                (target / rel).write_text("old", encoding="utf-8")
            (target / "harness" / "sweep.py").unlink()
            out = subprocess.run(update, capture_output=True, text=True).stdout
            self.assertIn("updated 2: harness/sweep.py, harness/verify.py", out)
            self.assertEqual(((target / "harness.json").read_text(), (target / "tools").exists()), ("old", False))
            self.assertEqual([p.read_text() for p in (target / "runs" / "old-harness").rglob("*.py")], ["old"])
            self.assertIn("no harness/ yet", subprocess.run([*update[:-1], tmp], capture_output=True, text=True).stderr)

    def test_update_waits_for_the_runner(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = self.scaffold(tmp, "tool")
            held = subprocess.Popen([sys.executable, "-B", "-c", "import sys,time;sys.path.insert(0,'harness');import common as c;x=c.hold(c.RUNS/'runner.lock');print(1,flush=True);time.sleep(30)"],
                                    cwd=target, stdout=subprocess.PIPE)
            held.stdout.readline()
            out = subprocess.run([sys.executable, "-B", str(REPO / "tools" / "new_project.py"), "--update", str(target)], capture_output=True, text=True).stdout
            held.kill()
            held.communicate()
            self.assertIn("the queue is running", out)


class PersonalLintTests(unittest.TestCase):
    def test_personal_rules_are_added(self) -> None:
        lint = REPO / "skills" / "ko-report-grounded" / "scripts" / "ko_tone_lint.py"
        with tempfile.TemporaryDirectory() as d:
            report, rules = Path(d) / "r.md", Path(d) / "lint.json"
            report.write_text("banned word here.\n", encoding="utf-8")
            rules.write_text(json.dumps({"a_hard": {"mine": "banned"}}), encoding="utf-8")
            for path, expected in ((rules, 1), (Path(d) / "missing.json", None)):
                out = subprocess.run([sys.executable, str(lint), "--family", "a", "--personal", str(path), str(report)],
                                     capture_output=True, text=True, check=True).stdout
                self.assertEqual(json.loads(out)["a_hard"].get("mine"), expected)


if __name__ == "__main__":
    unittest.main()
