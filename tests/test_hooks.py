"""Hook behavior on Claude Code and Codex style inputs."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOKS = Path(__file__).resolve().parent.parent / "hooks"


def run(script: str, payload: dict, home: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "HOME": home, "USERPROFILE": home}
    env.pop("HOOK_PROFILE", None)
    return subprocess.run([sys.executable, "-B", str(HOOKS / script)], input=json.dumps(payload), text=True,
                          capture_output=True, env=env, encoding="utf-8")


def bash(cmd: str) -> dict:
    return {"session_id": "s1", "tool_name": "Bash", "tool_input": {"command": cmd}}


class GuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_irreversible_blocks_and_allows(self) -> None:
        blocked = ["rclone purge remote:bucket/x", 'python -c "import shutil; shutil.rmtree(\'out\')"',
                   'ssh vm "rm -rf ~/runs"', "git push --force origin main", "git reset --hard HEAD~1",
                   "aws s3 rm s3://b/k", "Remove-Item -Recurse ./build", "git push origin :old-branch",
                   "rm -r -f out", "rm --recursive --force out", "rm out -fR", "git -C repo push -f", "git -C 'my repo' reset --hard", "git push origin +main",
                   "cd a && rm -rf b", "ls\nrm -rf b", "rm \\\n -rf b", "curl http://x/#top; rm -rf b", "bash -c 'cd a; rm -rf b'", "echo $(rm -rf b)",
                   "echo 'rm -rf b' | sh", "find . | xargs rm -rf", "python - <<'EOF'\nimport shutil\nshutil.rmtree('b')\nEOF", "git branch -D old"]
        allowed = ["rclone lsjson remote:", "rclone copy a remote:b", "git push origin main", "git status", "ls -la", "rm -r out", "git branch -d old",
                   "git commit -m 'guard: rm -rf and git push --force'", "grep -rn 'rm -rf' .", "echo 'git reset --hard is blocked'", "ls # rm -rf b",
                   "cat > notes.md <<'EOF'\nNever run rm -rf /\nEOF", "git commit -m \"$(cat <<'EOF'\nfix: it's rm -rf\nEOF\n)\"", "docker run --rm -it x"]
        for cmd in blocked:
            self.assertEqual(run("irreversible_guard.py", bash(cmd), self.home).returncode, 2, cmd)
        for cmd in allowed:
            self.assertEqual(run("irreversible_guard.py", bash(cmd), self.home).returncode, 0, cmd)

    def test_irreversible_approval_record(self) -> None:
        cmd = "rclone purge remote:scratch/tmp-123"
        appr = Path(self.home) / ".haharness" / "approvals"
        appr.mkdir(parents=True)
        (appr / "a.json").write_text(json.dumps({"status": "approved", "exact_paths": ["remote:scratch/tmp-123"],
                                                 "expires_utc": "2099-01-01T00:00:00Z"}), encoding="utf-8")
        self.assertEqual(run("irreversible_guard.py", bash(cmd), self.home).returncode, 0)
        for expires in ("2000-01-01T00:00:00Z", "2000-01-01T00:00:00", "soon", 5):
            (appr / "a.json").write_text(json.dumps({"status": "approved", "exact_paths": ["remote:scratch/tmp-123"], "expires_utc": expires}), encoding="utf-8")
            self.assertEqual(run("irreversible_guard.py", bash(cmd), self.home).returncode, 2, expires)

    def test_approval_covers_only_its_own_path(self) -> None:
        appr = Path(self.home) / ".haharness" / "approvals"
        appr.mkdir(parents=True)
        (appr / "a.json").write_text(json.dumps({"status": "approved", "exact_paths": ["/data/tmp", "C:\\work\\out", "/data/my dir"], "expires_utc": "2099-01-01"}), encoding="utf-8")
        for cmd, want in (("rm -rf /data/tmp", 0), ("rm -rf /data/tmp/", 0), ("rm -rf 'C:/work/out' /data/tmp", 0), ("rm -rf '/data/my dir'", 0), ("ssh vm 'rm -rf /data/tmp'", 0),
                          ("python -c \"import shutil; shutil.rmtree('/data/tmp')\"", 0), ("Remove-Item -Recurse -Force C:\\work\\out", 0), ("rd /s /q C:\\work\\out", 0),
                          ("rm -rf /data/tmp-important", 2), ("rm -rf /data/tmp/../x", 2), ("rm -rf /home # /data/tmp", 2), ("rm -rf /home /data/tmp", 2), ("rm -rf /data", 2),
                          ("rm -rf /data/tmp && rm -rf /home", 2), ("ls /data/tmp; rm -rf /home", 2), ("python -c \"import shutil; shutil.rmtree('/data/tmp2')\"", 2)):
            with self.subTest(cmd):
                self.assertEqual(run("irreversible_guard.py", bash(cmd), self.home).returncode, want)

    def test_codex_list_command(self) -> None:
        payload = {"tool_name": "Bash", "tool_input": {"command": ["bash", "-lc", "rclone sync a remote:b"]}}
        self.assertEqual(run("irreversible_guard.py", payload, self.home).returncode, 2)

    def test_attribution_guard(self) -> None:
        trailer = "Co-Authored-By: " + "Claude <x@y>"
        self.assertEqual(run("attribution_guard.py", bash(f'git commit -m "fix: a" -m "{trailer}"'), self.home).returncode, 2)
        self.assertEqual(run("attribution_guard.py", bash("git checkout -b claude/feature"), self.home).returncode, 2)
        self.assertEqual(run("attribution_guard.py", bash('git commit -m "fix: parser empty header"'), self.home).returncode, 0)
        for text in ("git branch --show-current | cat; ls .claude/settings.json", "git branch --show-current\nls .claude/settings.json"):
            self.assertEqual(run("attribution_guard.py", bash(text), self.home).returncode, 0, text)
        self.assertEqual(run("attribution_guard.py", bash("git branch -D codex/old"), self.home).returncode, 0)


class LoopTests(unittest.TestCase):
    def test_distinct_edits_do_not_trigger(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            for i in range(5):
                p = {"session_id": "s", "tool_name": "Edit", "tool_input": {"file_path": f"/repo/docs/f{i}.md"}}
                self.assertEqual(run("loop_detect.py", p, home).stdout, "")

    def test_identical_calls_trigger(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            p = {"session_id": "s", "tool_name": "Bash", "tool_input": {"command": "pytest -x"}}
            outs = [run("loop_detect.py", p, home).stdout for _ in range(3)]
            self.assertEqual(outs[:2], ["", ""])
            self.assertIn("loop-detect", outs[2])

    def test_sessions_are_separate(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            for s in ("a", "b", "c"):
                p = {"session_id": s, "tool_name": "Bash", "tool_input": {"command": "ls"}}
                self.assertEqual(run("loop_detect.py", p, home).stdout, "")


class PromptTests(unittest.TestCase):
    def test_evidence_gate_reads_negations(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            for text, blocked in (("과장이 있습니다", True), ("과장이 아닙니다", False), ("과장이 없습니다", False), ("This is misleading.", True), ("This is not misleading.", False)):
                tr = Path(home) / "t.jsonl"
                tr.write_text(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}) + "\n", encoding="utf-8")
                self.assertEqual("block" in run("evidence_gate.py", {"transcript_path": str(tr)}, home).stdout, blocked, text)

    def test_build_first_skips_automated_turns(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            note = "<task-notification> results 1234567890123 </task-notification>"
            self.assertEqual(run("build_first.py", {"prompt": note}, home).stdout, "")
            out = run("build_first.py", {"prompt": "results: acc 0.912, f1 0.887, n=12345"}, home).stdout
            self.assertIn("UserPromptSubmit", out)

    def test_pending_todos(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            tr = Path(home) / "t.jsonl"
            row = {"message": {"content": [{"type": "tool_use", "name": "TodoWrite",
                                            "input": {"todos": [{"content": "x", "status": "pending"}]}}]}}
            tr.write_text(json.dumps(row) + "\n", encoding="utf-8")
            out = run("pending_todos.py", {"transcript_path": str(tr)}, home).stdout
            self.assertEqual(json.loads(out)["decision"], "block")
            self.assertEqual(run("pending_todos.py", {"transcript_path": str(tr), "stop_hook_active": True}, home).stdout, "")


if __name__ == "__main__":
    unittest.main()
