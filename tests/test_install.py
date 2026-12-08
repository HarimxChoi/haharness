"""Installer: merge, idempotence, Codex edits and uninstall in a throwaway home."""
import json
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def install(home: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-B", str(REPO / "install.py"), "--home", str(home), *args],
                          capture_output=True, text=True, encoding="utf-8")


class InstallTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        (self.home / ".claude").mkdir()
        (self.home / ".codex").mkdir()
        (self.home / ".claude" / "CLAUDE.md").write_text("# Mine\nkeep this\n", encoding="utf-8")
        (self.home / ".claude" / "settings.json").write_text(json.dumps({
            "permissions": {"allow": ["Bash(make *)"], "deny": ["Bash(sudo *)"]},
            "hooks": {"SessionStart": [{"matcher": "", "hooks": [{"type": "command", "command": "other.sh"}]}],
                      "PostToolUse": [{"matcher": "", "hooks": [{"type": "command", "command": "old-loop.sh"}]}]},
            "modelSettings": {"m1": {"autoCompactWindow": 1000000}},
        }), encoding="utf-8")
        (self.home / ".codex" / "config.toml").write_text(
            'model = "m"\nmodel_reasoning_effort = "ultra"\nmodel_auto_compact_token_limit = 1000000\n'
            'approval_policy = "never"\n\n[features]\nhooks = true\n', encoding="utf-8")
        hh = self.home / ".haharness"
        hh.mkdir()
        (hh / "config.json").write_text(json.dumps({"legacy": {"hook_markers": ["old-loop.sh"]}}), encoding="utf-8")
        (hh / "local.md").write_text("## Local\n- local line\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_full_cycle(self) -> None:
        r = install(self.home)
        self.assertEqual(r.returncode, 0, r.stderr)
        md = (self.home / ".claude" / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("haharness:begin", md)
        self.assertIn("keep this", md)
        self.assertIn("local line", md)
        s = json.loads((self.home / ".claude" / "settings.json").read_text(encoding="utf-8"))
        self.assertIn("Bash(make *)", s["permissions"]["allow"])
        self.assertIn("Bash(rclone purge *)", s["permissions"]["deny"])
        cmds = [h["command"] for g in s["hooks"].values() for x in g for h in x["hooks"]]
        self.assertIn("other.sh", cmds)
        self.assertFalse(any("old-loop.sh" in c for c in cmds))
        self.assertTrue(any("irreversible_guard.py" in c for c in cmds))
        self.assertNotIn("modelSettings", s)
        self.assertEqual(s["effortLevel"], "medium")
        cfg = tomllib.loads((self.home / ".codex" / "config.toml").read_text(encoding="utf-8"))
        self.assertNotIn("model_reasoning_effort", cfg)
        self.assertEqual(cfg["approval_policy"], "never")
        deep = tomllib.loads((self.home / ".codex" / "deep.config.toml").read_text(encoding="utf-8"))
        self.assertEqual(deep["model_reasoning_effort"], "ultra")
        hooks = json.loads((self.home / ".codex" / "hooks.json").read_text(encoding="utf-8"))
        self.assertIn("PreToolUse", hooks["hooks"])
        self.assertTrue((self.home / ".agents" / "skills" / "sota-research" / "SKILL.md").exists())
        self.assertTrue((self.home / ".codex" / "agents" / "research-verifier.toml").exists())
        again = install(self.home)
        self.assertIn(" 1 file(s) changed", again.stdout)
        self.assertEqual(install(self.home, "--uninstall").returncode, 0)
        md = (self.home / ".claude" / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertNotIn("haharness:begin", md)
        self.assertIn("keep this", md)
        s = json.loads((self.home / ".claude" / "settings.json").read_text(encoding="utf-8"))
        self.assertFalse(any("haharness" in h["command"] for g in s["hooks"].values() for x in g for h in x["hooks"]))

    def test_dry_run_writes_nothing(self) -> None:
        before = (self.home / ".claude" / "settings.json").read_text(encoding="utf-8")
        self.assertEqual(install(self.home, "--dry-run").returncode, 0)
        self.assertEqual((self.home / ".claude" / "settings.json").read_text(encoding="utf-8"), before)
        self.assertFalse((self.home / ".haharness" / "hooks").exists())


if __name__ == "__main__":
    unittest.main()
