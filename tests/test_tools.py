"""Sanitizer patterns and the research scaffold with its held-out gate."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))
import check_sanitized  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
