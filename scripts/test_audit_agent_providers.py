#!/usr/bin/env python3
"""Unit tests for scripts/audit-agent-providers.py (stdlib unittest, macOS & Ubuntu)."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import stat
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

SCRIPT_PATH = Path(__file__).resolve().parent / "audit-agent-providers.py"
SPEC = importlib.util.spec_from_file_location("audit_agent_providers", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
MOD = importlib.util.module_from_spec(SPEC)
import sys

sys.modules[SPEC.name] = MOD
SPEC.loader.exec_module(MOD)


def make_executable(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


class TestAuditAgentProviders(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.home = self.root / "home"
        self.xdg = self.root / "xdg"
        self.bin_dir = self.root / "bin"
        self.home.mkdir()
        self.xdg.mkdir()
        self.bin_dir.mkdir()
        self.uvx = make_executable(self.bin_dir / "uvx")
        self.jbctx = make_executable(self.bin_dir / "jbcontext")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _which(self, name: str) -> Any:
        candidate = self.bin_dir / name
        if candidate.exists() and os.access(candidate, os.X_OK):
            return str(candidate)
        return None

    def _env(self, system: str = "Linux", procs: list[str] | None = None) -> Any:
        return MOD.Env(
            home=self.home,
            xdg_config_home=self.xdg,
            system=system,
            which=self._which,
            running_processes=procs if procs is not None else [],
        )

    def audit(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = MOD.main(["--no-instructions", "--json", *args], env=self._env())
        return rc, json.loads(buf.getvalue())

    def make_skill(self, root: Path, name: str) -> Path:
        folder = root / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text("PRIVATE_SKILL_CONTENT", encoding="utf-8")
        return folder

    def skill_policy(self, expectations: dict[str, list[str]]) -> str:
        path = self.root / "skills.json"
        path.write_text(json.dumps(expectations), encoding="utf-8")
        return str(path)

    def test_upstream_compares_package_trees_only_when_requested(self):
        from unittest.mock import patch

        manifest = Path(MOD.__file__).resolve().parents[1] / "skills/vendor/mattpocock/source.json"
        pins = json.loads(manifest.read_text())["trees"]
        trees = [dict(type="tree", path=p, sha=s) for p, s in pins.items()]
        trees[0]["sha"] = "0" * 40
        missing = trees.pop()
        with patch("urllib.request.urlopen") as fetch:
            self.audit()
            fetch.assert_not_called()
            fetch.return_value.__enter__.return_value = io.StringIO(
                json.dumps(dict(truncated=False, tree=trees))
            )
            rc, data = self.audit("--check-upstream", "--strict")
        self.assertEqual(rc, 1)
        statuses = data["skills"]["upstream"]
        self.assertEqual(statuses[Path(trees[0]["path"]).name], "changed upstream")
        self.assertEqual(statuses[Path(trees[1]["path"]).name], "current")
        self.assertEqual(statuses[Path(missing["path"]).name], "missing upstream")

    def test_upstream_failure_is_a_sanitized_warning(self):
        from unittest.mock import patch

        with patch("urllib.request.urlopen", side_effect=TimeoutError("private")):
            rc, data = self.audit("--check-upstream")
        self.assertEqual(rc, 0)
        self.assertNotIn("private", json.dumps(data))
        self.assertIn("upstream check unavailable", str(data["findings"]))

    def test_skill_expectations_use_shared_and_provider_locations(self):
        source = self.make_skill(self.home / ".agents/skills", "review")
        self.make_skill(self.home / ".agents/skills", "testing")
        self.make_skill(self.home / ".cursor/skills", "local-only")
        claude_skills = self.home / ".claude/skills"
        claude_skills.mkdir(parents=True)
        link = claude_skills / "review"
        link.symlink_to(source, target_is_directory=True)
        policy = self.skill_policy({
            "claude": ["review", "testing"], "codex": ["review"], "cursor": ["local-only"],
        })

        args = ("--skills-policy", policy, "--show-skill-names")
        rc, data = self.audit(*args)
        self.assertEqual(rc, 0)
        inventory = data["skills"]
        self.assertEqual(inventory["locations"]["~/.agents/skills"]["skills"], ["review", "testing"])
        self.assertEqual(inventory["locations"]["~/.claude/skills"]["skills"], ["review"])
        self.assertEqual(inventory["providers"]["codex"], ["~/.agents/skills"])
        self.assertEqual(inventory["expected"]["codex"], ["review"])
        self.assertEqual(
            {(finding["provider"], finding["message"]) for finding in data["findings"]},
            {("claude", "expected skill testing missing from provider locations"),
             ("cursor", "expected skill local-only missing from ~/.agents/skills")},
        )
        self.assertEqual(self.audit(*args, "--strict")[0], 1)
        self.assertEqual(self.audit(*args, "--only", "codex", "--strict")[0], 0)
        self.assertEqual(link.readlink(), source)
        self.assertFalse((claude_skills / "testing").exists())

    def test_skill_links_and_collisions_are_reported_without_disclosing_paths(self):
        shared = self.home / ".agents/skills"
        source = self.make_skill(shared, "private-review")
        self.make_skill(shared, "private-testing")
        native = self.xdg / "opencode/skills"
        self.make_skill(native, "private-review")
        (native / "private-testing").symlink_to(shared / "private-testing")
        (native / "private-link").symlink_to(self.root / "PRIVATE_TARGET")
        (native / "private-entrypoint").mkdir()
        (native / "private-entrypoint/SKILL.md").symlink_to("PRIVATE_TARGET")
        (native / "private-incomplete").mkdir()
        # A symlinked root still has its direct skill entries inspected.
        claude_skills = self.home / ".claude/skills"
        claude_skills.parent.mkdir()
        linked_root = self.root / "claude-linked"
        linked_root.mkdir()
        claude_skills.symlink_to(linked_root)
        (linked_root / "private-review").symlink_to(source)

        _, data = self.audit("--only", "opencode")
        findings = data["findings"]
        self.assertEqual(len([f for f in findings if "name collision" in f["message"]]), 1)
        self.assertEqual(len([f for f in findings if "broken link" in f["message"]]), 2)
        self.assertEqual(len([f for f in findings if "missing a regular SKILL.md" in f["message"]]), 1)
        self.assertTrue(all(f["category"] == "skill" for f in findings))
        for secret in ("private-", "PRIVATE_TARGET", "PRIVATE_SKILL_CONTENT", str(self.root)):
            self.assertNotIn(secret, json.dumps(data))
        self.assertEqual(data["summary"]["errors"], 2)

    def test_broken_skill_root_and_human_output(self):
        (self.home / ".cursor").mkdir()
        (self.home / ".cursor/skills").symlink_to("missing")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = MOD.main(["--no-instructions", "--only", "cursor"], env=self._env())
        self.assertEqual(rc, 1)
        self.assertIn("== User-level skill inventory ==", buf.getvalue())
        self.assertIn("broken link at ~/.cursor/skills", buf.getvalue())
        self.assertNotIn("[symlink]", buf.getvalue())

    def test_skill_policy_rejects_bad_provider_and_path_without_echoing_values(self):
        for expectations in ({"private-provider": ["review"]}, {"codex": ["../private-target"]}):
            with self.subTest(expectations=expectations):
                err = io.StringIO()
                with redirect_stderr(err), self.assertRaises(SystemExit) as exc:
                    self.audit("--skills-policy", self.skill_policy(expectations))
                self.assertEqual(exc.exception.code, 2)
                self.assertIn("--skills-policy", err.getvalue())
                self.assertNotIn("private-", err.getvalue())

    def test_majority_counts_empty_providers_and_reports_drift(self):
        for name in (".claude", ".cursor", ".gemini", ".junie"):
            (self.home / name).mkdir()
        for path in (".claude.json", ".cursor/mcp.json", ".gemini/settings.json"):
            servers = {"shared": {"command": "uvx"}}
            if "gemini" not in path:
                servers["tie"] = {"command": "uvx"}
            (self.home / path).write_text(json.dumps({"mcpServers": servers}))
        rc, data = self.audit("--strict", "--public-server", "shared")
        self.assertEqual(data["baseline_mcp_servers"], ["shared"])
        self.assertEqual([f["provider"] for f in data["findings"]], ["junie"])
        self.assertEqual(rc, 1)
        self.assertEqual(self.audit("--canonical", "junie")[0], 1)

    def test_malformed_configs_are_isolated(self):
        (self.home / ".claude.json").write_bytes(b'\xff')
        (self.home / ".cursor").mkdir()
        (self.home / ".cursor/mcp.json").write_text('{"mcpServers": []}')
        (self.home / ".gemini").mkdir()
        (self.home / ".gemini/settings.json").write_text('{"mcpServers":{"bad":42}}')
        (self.home / ".codex").mkdir()
        (self.home / ".codex/config.toml").write_bytes(b'\xff')
        rc, data = self.audit()
        self.assertEqual(rc, 1)
        self.assertEqual(data["summary"]["errors"], 4)

    def test_invalid_command_and_no_command_disclosure(self):
        servers = {"bad": {"command": "tool --token PRIVATE_VALUE"},
                   "long": {"command": "/" + "x" * 500},
                   "null": {"command": "bad\x00name"}}
        (self.home / ".claude.json").write_text(json.dumps({"mcpServers": servers}))
        for flags in ([], ["--json"]):
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(MOD.main(["--no-instructions", *flags], self._env()), 1)
            self.assertNotIn("PRIVATE_VALUE", buf.getvalue())
            if flags:
                self.assertEqual(json.loads(buf.getvalue())["summary"]["errors"], 3)

    def test_dangling_config_and_root_links(self):
        for name in (".claude.json", ".cursor"):
            (self.home / name).symlink_to("missing")
        rc, data = self.audit()
        self.assertEqual(rc, 1)
        self.assertEqual({f["provider"] for f in data["findings"]}, {"cursor", "claude"})

    def test_fallback_preserves_quoted_names_and_ends_at_array_table(self):
        raw = """[mcp_servers."a.b"]
command = "uvx"
[[hooks.SessionStart]]
command = "unrelated"
"""
        self.assertEqual(MOD._parse_codex_toml_fallback(raw), {"a.b": {"command": "uvx"}})

    def test_skipped_and_missing_instruction_checker(self):
        ok, _ = MOD.run_personal_instructions_check(SCRIPT_PATH.parent, None, {"cursor"})
        self.assertIsNone(ok)
        ok, _ = MOD.run_personal_instructions_check(self.root, None, {"claude"})
        self.assertIs(ok, False)

    def test_process_arguments_do_not_imply_running_ide(self):
        env = self._env(procs=["vim /work/.idea/workspace.xml"])
        self.assertEqual(MOD._ide_process_status("IntelliJIdea2026.3", env), "no_match")

    def test_unknown_ide_status_is_not_stopped(self):
        from unittest.mock import patch

        env = self._env()
        env.running_processes = None
        with patch.object(MOD.subprocess, "run", side_effect=OSError):
            self.assertEqual(MOD._ide_process_status("CLion2026.3", env), "unknown")
            self.assertIsNone(MOD.is_jetbrains_ide_running("CLion2026.3", env))
        env.running_processes = ["java -Didea.paths.selector=CLion2026.3"]
        self.assertTrue(MOD.is_jetbrains_ide_running("CLion2026.3", env))

    def test_empty_commands_and_invalid_switches_fail(self):
        (self.home / ".claude.json").write_text('{"mcpServers":{"bad":{"command":""}}}')
        (self.xdg / "opencode").mkdir()
        (self.xdg / "opencode/opencode.json").write_text(
            '{"mcp":{"bad":{"type":"local","command":[]}}}'
        )
        (self.home / ".cursor").mkdir()
        (self.home / ".cursor/mcp.json").write_text(
            '{"mcpServers":{"bad":{"command":"uvx","enabled":"false"}}}'
        )
        self.assertEqual(self.audit()[1]["summary"]["errors"], 3)

    def test_invalid_scope_cannot_report_success(self):
        for scope in ("", "curser", "cursor,curser"):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.audit("--only", scope)

    def test_wiring_output_excludes_source_path(self):
        from unittest.mock import patch

        source = self.root / "PRIVATE_VALUE"
        source.touch()
        (self.home / ".claude").mkdir()
        with patch.dict(os.environ, HOME=str(self.home)):
            ok, lines = MOD.run_personal_instructions_check(
                SCRIPT_PATH.parent, str(source), {"claude"}
            )
        self.assertFalse(ok)
        self.assertIn("0/1 detected providers wired", lines)
        self.assertNotIn("PRIVATE_VALUE", str(lines))

    def test_only_limits_directory_access(self):
        from unittest.mock import patch

        (self.home / ".cursor").mkdir()
        (self.xdg / "JetBrains").mkdir()
        with patch.object(Path, "iterdir", side_effect=PermissionError) as listing:
            self.assertEqual(self.audit("--only", "claude")[0], 0)
            listing.assert_not_called()
            self.assertEqual(self.audit("--only", "jetbrains")[0], 1)

    def test_unverified_transport_and_empty_hook(self):
        (self.home / ".claude.json").write_text('{"mcpServers":{"unknown":{}}}')
        self.assertEqual(self.audit("--strict")[1]["summary"]["warnings"], 1)
        (self.home / ".claude").mkdir()
        (self.home / ".claude/settings.json").write_text(
            '{"hooks":{"Start":[{"hooks":[{"type":"command","command":""}]}]}}'
        )
        self.assertEqual(self.audit()[1]["summary"]["errors"], 1)

    def test_private_labels_are_aliased_before_findings_and_parity(self):
        secret = "PRIVATE_VALUE"
        self.home = self.home / secret
        self.xdg = self.xdg / secret
        (self.home / ".claude").mkdir(parents=True)
        (self.home / ".cursor").mkdir()
        (self.home / ".cursor" / secret).symlink_to("missing")
        (self.home / ".claude/settings.json").write_text(json.dumps({
            "hooks": {secret: [{"hooks": [{"type": "command", "command": "missing"}]}]}
        }))
        config = json.dumps({"mcpServers": {
            secret: {"command": "missing"}, "safe": {"command": "uvx"},
            "server-1": {"command": "uvx"},
        }})
        for path in (".claude.json", ".cursor/mcp.json"):
            (self.home / path).write_text(config)
        options = self.xdg / "JetBrains" / secret / "options"
        options.mkdir(parents=True)
        (options / "llm.mcpServers.xml").write_text(
            f'<app><McpServerConfigurationProperties><option name="name" value="{secret}"/>'
            '</McpServerConfigurationProperties></app>'
        )
        for flags in ([], ["--json"]):
            buf = io.StringIO()
            with redirect_stdout(buf):
                MOD.main(["--no-instructions", *flags], self._env())
            self.assertNotIn(secret, buf.getvalue())
            if flags:
                data = json.loads(buf.getvalue())
                self.assertEqual(len(set(data["baseline_mcp_servers"])), 3)
                alias = data["providers"][-1]["mcp_servers"][0]["name"]
                self.assertIn(alias, data["baseline_mcp_servers"])
                self.assertTrue(any(alias in f["message"] for f in data["findings"]))
        data = self.audit("--public-server", "safe", "--public-server", "server-1")[1]
        self.assertIn("safe", data["baseline_mcp_servers"])
        self.assertEqual(len(set(data["baseline_mcp_servers"])), 3)

    def test_no_process_match_does_not_confirm_closure(self):
        options = self.xdg / "JetBrains/CLion2026.3/options"
        options.mkdir(parents=True)
        (options / "llm.mcpServers.xml").write_text("<app/>")
        report = self.audit()[1]["providers"][0]
        self.assertIsNone(report["ide_running"])
        self.assertEqual(report["ide_process_status"], "no_match")
        for proc in ("java -Didea.platform.prefix=CLion com.intellij.idea.Main",
                     "/opt/clion/bin/clion.sh", "java -Didea.paths.selector=CLion2026.3"):
            self.assertTrue(MOD.is_jetbrains_ide_running("CLion2026.3", self._env(procs=[proc])))

    def test_ubuntu_healthy_stack_and_secret_redaction(self) -> None:
        secret = "SUPER_SECRET_TOKEN_DO_NOT_LEAK_98765"

        # Claude Code
        (self.home / ".claude.json").write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "mcp-atlassian": {
                            "command": str(self.uvx),
                            "args": ["mcp-atlassian"],
                            "env": {"JIRA_API_TOKEN": secret},
                        },
                        "jbcontext": {"command": str(self.jbctx), "args": ["mcp"]},
                    }
                }
            ),
            encoding="utf-8",
        )

        # Cursor
        (self.home / ".cursor").mkdir()
        (self.home / ".cursor" / "mcp.json").write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "mcp-atlassian": {"command": "uvx", "env": {"TOKEN": secret}},
                        "jbcontext": {"command": "jbcontext"},
                    }
                }
            ),
            encoding="utf-8",
        )

        # OpenCode (JSONC with comments, URL in string, trailing comma)
        opencode_dir = self.xdg / "opencode"
        opencode_dir.mkdir(parents=True)
        (opencode_dir / "opencode.jsonc").write_text(
            """{
              // comment with https://example.com
              "mcp": {
                "mcp-atlassian": {
                  "type": "local",
                  "command": ["uvx", "mcp-atlassian"],
                  "environment": {"JIRA_API_TOKEN": "SUPER_SECRET_TOKEN_DO_NOT_LEAK_98765"},
                },
                "jbcontext": {
                  "type": "local",
                  "command": ["jbcontext", "mcp"],
                },
              },
            }""",
            encoding="utf-8",
        )

        # Codex TOML
        (self.home / ".codex").mkdir()
        (self.home / ".codex" / "config.toml").write_text(
            f"""
[mcp_servers.mcp-atlassian]
command = "uvx"
args = ["mcp-atlassian"]

[mcp_servers.mcp-atlassian.env]
JIRA_API_TOKEN = "{secret}"

[mcp_servers.jbcontext]
command = "jbcontext"
args = ["mcp"]
""",
            encoding="utf-8",
        )

        # JetBrains on Ubuntu (XDG_CONFIG_HOME/JetBrains/CLion2026.3/options/llm.mcpServers.xml)
        jb_opts = self.xdg / "JetBrains" / "CLion2026.3" / "options"
        jb_opts.mkdir(parents=True)
        (jb_opts / "llm.mcpServers.xml").write_text(
            """<application>
  <component name="McpApplicationServerCommands">
    <commands>
      <McpServerConfigurationProperties>
        <option name="enabled" value="true" />
        <option name="name" value="mcp-atlassian" />
      </McpServerConfigurationProperties>
    </commands>
  </component>
</application>""",
            encoding="utf-8",
        )

        env = self._env(system="Linux")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = MOD.main(["--no-instructions", "--strict"], env=env)
        human_out = buf.getvalue()
        self.assertEqual(rc, 0, human_out)
        self.assertNotIn(secret, human_out)
        self.assertIn("jetbrains:CLion2026.3", human_out)

        buf_json = io.StringIO()
        with redirect_stdout(buf_json):
            rc_json = MOD.main(
                ["--no-instructions", "--json", "--public-server", "jbcontext",
                 "--public-server", "mcp-atlassian"], env=env
            )
        json_out = buf_json.getvalue()
        self.assertEqual(rc_json, 0)
        self.assertNotIn(secret, json_out)
        parsed = json.loads(json_out)
        self.assertEqual(parsed["summary"]["errors"], 0)
        self.assertEqual(parsed["summary"]["warnings"], 0)
        self.assertEqual(parsed["baseline_mcp_servers"], ["jbcontext", "mcp-atlassian"])

    def test_macos_jetbrains_disabled_and_running_warning(self) -> None:
        jb_opts = (
            self.home
            / "Library"
            / "Application Support"
            / "JetBrains"
            / "CLion2026.3"
            / "options"
        )
        jb_opts.mkdir(parents=True)
        (jb_opts / "llm.mcpServers.xml").write_text(
            """<application>
  <component name="McpApplicationServerCommands">
    <commands>
      <McpServerConfigurationProperties>
        <option name="enabled" value="false" />
        <option name="name" value="mcp-atlassian" />
      </McpServerConfigurationProperties>
    </commands>
  </component>
</application>""",
            encoding="utf-8",
        )

        env = self._env(system="Darwin", procs=["/Applications/CLion.app/Contents/MacOS/clion"])
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = MOD.main(["--no-instructions", "--public-server", "mcp-atlassian"], env=env)
        out = buf.getvalue()
        self.assertEqual(rc, 1)
        self.assertIn("[IDE RUNNING]", out)
        self.assertIn("IDE is currently running", out)
        self.assertIn("mcp-atlassian", out)

    def test_parity_drift_broken_symlink_bad_cmd_and_bad_hook(self) -> None:
        # Cursor has 2 servers, one with missing binary
        (self.home / ".cursor").mkdir()
        (self.home / ".cursor" / "mcp.json").write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "mcp-atlassian": {"command": str(self.uvx)},
                        "missing-bin": {"command": "/no/such/binary"},
                    }
                }
            ),
            encoding="utf-8",
        )

        # Junie only has 1 server -> drift when canonical=cursor, plus bad hook
        (self.home / ".junie" / "mcp").mkdir(parents=True)
        (self.home / ".junie" / "mcp" / "mcp.json").write_text(
            json.dumps({"mcpServers": {"mcp-atlassian": {"command": str(self.uvx)}}}),
            encoding="utf-8",
        )
        (self.home / ".junie" / "config.json").write_text(
            json.dumps(
                {
                    "hooks": {
                        "UserPromptSubmit": [
                            {
                                "id": "broken",
                                "hooks": [
                                    {
                                        "type": "command",
                                        "command": "$HOME/.junie/hooks/does-not-exist.sh",
                                    }
                                ],
                            }
                        ]
                    }
                }
            ),
            encoding="utf-8",
        )

        # Broken symlink in ~/.claude/rules/personal.md
        (self.home / ".claude" / "rules").mkdir(parents=True)
        (self.home / ".claude" / "rules" / "personal.md").symlink_to(
            self.home / "nonexistent-personal.md"
        )

        env = self._env(system="Linux")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = MOD.main(["--no-instructions", "--canonical", "cursor", "--json"], env=env)
        self.assertEqual(rc, 1)
        data = json.loads(buf.getvalue())
        categories = {(f["severity"], f["category"], f["provider"]) for f in data["findings"]}
        self.assertIn(("error", "mcp", "cursor"), categories)
        self.assertIn(("warning", "mcp", "junie"), categories)
        self.assertIn(("error", "symlink", "claude"), categories)
        self.assertIn(("error", "hook", "junie"), categories)

    def test_codex_toml_fallback_parser(self) -> None:
        sample = """
[mcp_servers.mcp-atlassian]
command = "/usr/local/bin/uvx"
enabled = true

[mcp_servers.mcp-atlassian.env]
JIRA_API_TOKEN = "secret"

[mcp_servers."remote-srv"]
url = "https://example.invalid/mcp"
enabled = false
"""
        parsed = MOD._parse_codex_toml_fallback(sample)
        self.assertEqual(
            parsed,
            {
                "mcp-atlassian": {"command": "/usr/local/bin/uvx", "enabled": True},
                "remote-srv": {"url": "https://example.invalid/mcp", "enabled": False},
            },
        )

    def test_strict_fails_on_warnings_only(self) -> None:
        (self.home / ".cursor").mkdir()
        (self.home / ".cursor" / "mcp.json").write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "mcp-atlassian": {"command": str(self.uvx)},
                        "jbcontext": {"command": str(self.jbctx)},
                    }
                }
            ),
            encoding="utf-8",
        )
        (self.home / ".junie" / "mcp").mkdir(parents=True)
        (self.home / ".junie" / "mcp" / "mcp.json").write_text(
            json.dumps({"mcpServers": {"mcp-atlassian": {"command": str(self.uvx)}}}),
            encoding="utf-8",
        )

        env = self._env(system="Linux")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc_normal = MOD.main(["--no-instructions", "--canonical", "cursor"], env=env)
        self.assertEqual(rc_normal, 0)

        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            rc_strict = MOD.main(["--no-instructions", "--canonical", "cursor", "--strict"], env=env)
        self.assertEqual(rc_strict, 1)


if __name__ == "__main__":
    unittest.main()
