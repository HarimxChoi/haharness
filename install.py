"""Install the haharness operator layer for Claude Code and Codex, with backups and a local overlay."""
import argparse
import json
import re
import shutil
import sys
import time
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parent
VERSION = (REPO / "VERSION").read_text(encoding="utf-8").strip()
BEGIN, END = "<!-- haharness:begin -->", "<!-- haharness:end -->"
NOTE = "<!-- Managed by haharness. Edit the repo or ~/.haharness/local.md, then rerun the installer. -->"
DEFAULT_CONFIG = {
    "agents": ["claude", "codex"],
    "modules": {"guards": True, "loop": True, "pending_todos": True, "evidence": False, "statusline": True,
                "tokens": True},
    "instructions_mode": "block",
    "codex": {"deep_profile": "deep", "deep_effort": "xhigh"},
    "legacy": {"hook_markers": [], "disable_plugins": [], "retire_skills": [], "retire_commands": [],
               "retire_agents": [], "retire_paths": []},
}
CLAUDE_HOOKS = [  # (module, event, matcher, script)
    ("guards", "PreToolUse", "Bash|PowerShell", "attribution_guard.py"),
    ("guards", "PreToolUse", "Bash|PowerShell", "irreversible_guard.py"),
    ("loop", "PostToolUse", "", "loop_detect.py"),
    ("pending_todos", "Stop", "", "pending_todos.py"),
    ("evidence", "UserPromptSubmit", "", "build_first.py"),
    ("evidence", "Stop", "", "evidence_gate.py"),
]
CODEX_HOOKS = [h for h in CLAUDE_HOOKS if h[3] in {"attribution_guard.py", "irreversible_guard.py", "loop_detect.py",
                                                   "build_first.py"}]


class Installer:
    def __init__(self, home: Path, dry_run: bool, python: str):
        self.home, self.dry, self.python = home, dry_run, python
        self.hh = home / ".haharness"
        self.claude, self.codex, self.agents_dir = home / ".claude", home / ".codex", home / ".agents"
        self.backup = self.hh / "backups" / time.strftime("%Y%m%d-%H%M%S")
        self.log: list[str] = []
        self.written: list[str] = []
        self.config = self.load_config()

    # ---------- helpers ----------
    def say(self, msg: str) -> None:
        self.log.append(msg)
        print(("[dry-run] " if self.dry else "") + msg)

    def load_config(self) -> dict:
        cfg = json.loads(json.dumps(DEFAULT_CONFIG))
        path = self.hh / "config.json"
        if path.is_file():
            user = json.loads(path.read_text(encoding="utf-8"))
            for k, v in user.items():
                cfg[k] = {**cfg[k], **v} if isinstance(v, dict) and isinstance(cfg.get(k), dict) else v
        return cfg

    def on(self, module: str) -> bool:
        return bool(self.config["modules"].get(module))

    def save_backup(self, path: Path) -> None:
        if path.exists() and not self.dry:
            dst = self.backup / path.relative_to(self.home)
            dst.parent.mkdir(parents=True, exist_ok=True)
            (shutil.copytree if path.is_dir() else shutil.copy2)(path, dst)

    def write(self, path: Path, text: str) -> None:
        if path.exists() and path.read_text(encoding="utf-8") == text:
            return
        self.save_backup(path)
        self.say(f"write {path}")
        self.written.append(str(path))
        if not self.dry:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    def copy_tree(self, src: Path, dst: Path) -> None:
        for f in sorted(src.rglob("*")):
            if f.is_file() and "__pycache__" not in f.parts:
                self.write(dst / f.relative_to(src), f.read_text(encoding="utf-8"))

    def retire(self, path: Path) -> None:
        if path.exists():
            self.say(f"retire {path} -> backup")
            self.save_backup(path)
            if not self.dry:
                (shutil.rmtree if path.is_dir() else Path.unlink)(path)

    def hook_cmd(self, script: str) -> str:
        py, hook = self.python.replace("\\", "/"), (self.hh / "hooks" / script).as_posix()
        return f"{py} -B {hook}" if " " not in py + hook else f'"{py}" -B "{hook}"'

    def instructions(self) -> str:
        body = (REPO / "core" / "instructions.md").read_text(encoding="utf-8").rstrip()
        local = self.hh / "local.md"
        if local.is_file():
            body += "\n\n" + local.read_text(encoding="utf-8").rstrip()
        return f"{BEGIN}\n{NOTE}\n\n{body}\n\n{END}\n"

    def put_block(self, path: Path) -> None:
        block = self.instructions()
        old = path.read_text(encoding="utf-8") if path.exists() else ""
        if self.config["instructions_mode"] == "replace":
            new = block
        elif BEGIN in old and END in old:
            after = old[old.index(END) + len(END):].lstrip("\n")
            new = old[:old.index(BEGIN)] + block + ("\n" + after if after.strip() else "")
        else:
            new = block + ("\n" + old if old.strip() else "")
        self.write(path, new)

    # ---------- shared ----------
    def install_shared(self) -> None:
        for d in ("hooks", "tools", "templates", "core"):
            self.copy_tree(REPO / d, self.hh / d)
        self.write(self.hh / "VERSION", VERSION + "\n")
        readme = self.hh / "approvals" / "README.md"
        self.write(readme, "Approval records for irreversible commands (one JSON file each):\n\n"
                   '{"status": "approved", "exact_paths": ["<exact path in the command>"], '
                   '"expires_utc": "2030-01-01T00:00:00Z", "note": "who approved what, when"}\n')
        cfg = self.hh / "config.json"
        if not cfg.exists():
            self.write(cfg, json.dumps(DEFAULT_CONFIG, indent=2) + "\n")

    # ---------- Claude Code ----------
    def install_claude(self) -> None:
        self.put_block(self.claude / "CLAUDE.md")
        for kind in ("agents", "commands", "rules"):
            self.copy_tree(REPO / "claude" / kind, self.claude / kind)
        self.copy_tree(REPO / "skills", self.claude / "skills")
        legacy = self.config["legacy"]
        for name in legacy["retire_skills"]:
            self.retire(self.claude / "skills" / name)
        for name in legacy["retire_commands"]:
            self.retire(self.claude / "commands" / f"{name}.md")
        for name in legacy["retire_agents"]:
            self.retire(self.claude / "agents" / f"{name}.md")
        for rel in legacy.get("retire_paths", []):
            self.retire(self.home / rel)
        path = self.claude / "settings.json"
        settings = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        self.write(path, json.dumps(self.merge_claude(settings), indent=2, ensure_ascii=False) + "\n")

    def merge_claude(self, s: dict) -> dict:
        frag = json.loads((REPO / "claude" / "settings.json").read_text(encoding="utf-8"))
        if not self.on("tokens"):
            for k in ("effortLevel", "promptSuggestionEnabled", "awaySummaryEnabled"):
                frag.pop(k, None)
        local = self.hh / "claude.settings.json"
        for layer in [frag] + ([json.loads(local.read_text(encoding="utf-8"))] if local.is_file() else []):
            s = deep_merge(s, layer)
        markers = ["haharness"] + self.config["legacy"]["hook_markers"]
        hooks = s.get("hooks") or {}
        for event in list(hooks):
            kept = []
            for group in hooks[event]:
                group["hooks"] = [h for h in group.get("hooks", []) if not any(m in h.get("command", "") for m in markers)]
                if group["hooks"]:
                    kept.append(group)
            hooks[event] = kept
        for module, event, matcher, script in CLAUDE_HOOKS:
            if self.on(module):
                hooks.setdefault(event, []).append(
                    {"matcher": matcher, "hooks": [{"type": "command", "command": self.hook_cmd(script), "timeout": 10}]})
        s["hooks"] = {k: v for k, v in hooks.items() if v}
        if self.on("statusline"):
            s["statusLine"] = {"type": "command", "command": self.hook_cmd("statusline.py"), "padding": 1}
        if self.on("tokens"):
            for model, cfg in (s.get("modelSettings") or {}).items():
                if isinstance(cfg, dict) and cfg.pop("autoCompactWindow", None) is not None:
                    self.say(f"claude: {model} autoCompactWindow override removed (back to auto)")
            s["modelSettings"] = {k: v for k, v in (s.get("modelSettings") or {}).items() if v}
            if not s["modelSettings"]:
                s.pop("modelSettings")
        for name in self.config["legacy"]["retire_skills"]:
            (s.get("skillOverrides") or {}).pop(name, None)
        for plugin in self.config["legacy"]["disable_plugins"]:
            if plugin in (s.get("enabledPlugins") or {}):
                s["enabledPlugins"][plugin] = False
                self.say(f"claude: plugin {plugin} disabled (its hooks are replaced)")
        return s

    # ---------- Codex ----------
    def install_codex(self) -> None:
        self.put_block(self.codex / "AGENTS.md")
        if (self.codex / "AGENTS.override.md").exists():
            self.say("codex: AGENTS.override.md exists and takes precedence over AGENTS.md; merge it by hand")
        self.copy_tree(REPO / "codex" / "agents", self.codex / "agents")
        self.copy_tree(REPO / "codex" / "rules", self.codex / "rules")
        self.copy_tree(REPO / "skills", self.agents_dir / "skills")
        for name in self.config["legacy"]["retire_skills"]:
            for root in (self.agents_dir / "skills", self.codex / "skills"):
                self.retire(root / name)
        path = self.codex / "hooks.json"
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        hooks = data.get("hooks") or {}
        for event in list(hooks):
            hooks[event] = [g for g in ({**g, "hooks": [h for h in g.get("hooks", []) if "haharness" not in
                                        h.get("command", "") + h.get("commandWindows", "")]} for g in hooks[event])
                            if g["hooks"]]
        for module, event, matcher, script in CODEX_HOOKS:
            if self.on(module):
                cmd = self.hook_cmd(script)
                hooks.setdefault(event, []).append({"matcher": matcher or "*", "hooks": [
                    {"type": "command", "command": cmd, "commandWindows": cmd, "timeout": 10}]})
        data["hooks"] = {k: v for k, v in hooks.items() if v}
        self.write(path, json.dumps(data, indent=2) + "\n")
        if self.on("tokens"):
            self.codex_tokens()

    def codex_tokens(self) -> None:
        path = self.codex / "config.toml"
        if not path.exists():
            return
        text = path.read_text(encoding="utf-8")
        head, sep, rest = text.partition("\n[")
        effort = re.search(r'(?m)^model_reasoning_effort\s*=\s*"([^"]+)"', head)
        new_head = re.sub(r"(?m)^(model_reasoning_effort|model_auto_compact_token_limit)\s*=.*\n?", "", head)
        if new_head != head:
            new = new_head + sep + rest
            tomllib.loads(new)
            self.write(path, new)
            self.say("codex: base effort and auto-compact overrides removed (model defaults)")
        prof = self.config["codex"]
        deep = self.codex / f"{prof['deep_profile']}.config.toml"
        if not deep.exists():
            level = effort.group(1) if effort else prof["deep_effort"]
            self.write(deep, f'# haharness escalation profile: codex --profile {prof["deep_profile"]}\n'
                             f'model_reasoning_effort = "{level}"\n')

    # ---------- uninstall ----------
    def uninstall(self) -> None:
        for path in (self.claude / "CLAUDE.md", self.codex / "AGENTS.md"):
            if path.exists():
                old = path.read_text(encoding="utf-8")
                if BEGIN in old and END in old:
                    self.write(path, (old[:old.index(BEGIN)] + old[old.index(END) + len(END):].lstrip("\n")))
        settings = self.claude / "settings.json"
        if settings.exists():
            s = json.loads(settings.read_text(encoding="utf-8"))
            for event in list(s.get("hooks") or {}):
                s["hooks"][event] = [g for g in ({**g, "hooks": [h for h in g.get("hooks", [])
                                                                 if "haharness" not in h.get("command", "")]}
                                                 for g in s["hooks"][event]) if g["hooks"]]
            if "haharness" in json.dumps(s.get("statusLine", "")):
                s.pop("statusLine")
            self.write(settings, json.dumps(s, indent=2, ensure_ascii=False) + "\n")
        hooks_json = self.codex / "hooks.json"
        if hooks_json.exists():
            d = json.loads(hooks_json.read_text(encoding="utf-8"))
            for event in list(d.get("hooks") or {}):
                d["hooks"][event] = [g for g in ({**g, "hooks": [h for h in g.get("hooks", [])
                                                                 if "haharness" not in h.get("command", "")]}
                                                 for g in d["hooks"][event]) if g["hooks"]]
            self.write(hooks_json, json.dumps(d, indent=2) + "\n")
        self.say(f"settings values and copied skills stay; restore any file from {self.hh / 'backups'} if needed")


def deep_merge(base: dict, layer: dict) -> dict:
    out = dict(base)
    for k, v in layer.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        elif isinstance(v, list) and isinstance(out.get(k), list):
            out[k] = out[k] + [x for x in v if x not in out[k]]
        else:
            out[k] = v
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--agents", help="comma list: claude,codex (default: config, limited to installed agents)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--home", type=Path, default=Path.home(), help=argparse.SUPPRESS)
    a = ap.parse_args()
    if sys.version_info < (3, 11):
        sys.exit("haharness needs Python 3.11+")
    inst = Installer(a.home, a.dry_run, sys.executable)
    if a.uninstall:
        inst.uninstall()
        return 0
    wanted = a.agents.split(",") if a.agents else inst.config["agents"]
    present = {"claude": inst.claude.exists(), "codex": inst.codex.exists()}
    inst.install_shared()
    for agent in wanted:
        if not present.get(agent) and not a.agents:
            inst.say(f"{agent}: not installed here, skipped")
            continue
        (inst.install_claude if agent == "claude" else inst.install_codex)()
    inst.write(inst.hh / "installed.json", json.dumps({"version": VERSION, "repo": str(REPO), "agents": wanted,
                                                      "written": inst.written, "backup": str(inst.backup)},
                                                     indent=1) + "\n")
    inst.say(f"haharness {VERSION}: {len(inst.written)} file(s) changed; backups in {inst.backup}")
    if "codex" in wanted and present["codex"]:
        inst.say("codex: open /hooks once to review and trust the new hooks")
    return 0


if __name__ == "__main__":
    sys.exit(main())
