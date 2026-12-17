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
from contextlib import redirect_stdout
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
            rc_json = MOD.main(["--no-instructions", "--json"], env=env)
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
            rc = MOD.main(["--no-instructions"], env=env)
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
