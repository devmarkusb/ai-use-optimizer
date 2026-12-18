#!/usr/bin/env python3
"""Audit and triage local AI agent providers on macOS and Ubuntu.

Read-only by default. Inspects detected local AI coding agents and IDEs for:

- Personal instructions wiring (delegates to scripts/wire-personal-instructions.py --check),
- User-level skill inventory and optional per-provider skill expectations,
- MCP server inventory, parity drift, disabled entries, and command binary health,
- JetBrains IDE llm.mcpServers.xml state plus live-process warnings (IDE may overwrite XML on quit),
- Broken symlinks across provider config directories,
- Hook command health (Junie, Claude Code).

Security: never prints or emits environment variables, API keys, tokens, headers, or URLs.
Pure Python 3.9+ stdlib; works on macOS and Ubuntu without external dependencies.
"""

from __future__ import annotations

import argparse
import errno
import json
import os
import platform
import re
import shlex
import shutil
import stat
import subprocess
import sys
import urllib.request
import xml.etree.ElementTree as ET
from http.client import HTTPException
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

try:
    import tomllib  # type: ignore[import-not-found]
except ModuleNotFoundError:
    tomllib = None  # Python 3.9 / 3.10 fallback handled below.


SKIP_SYMLINK_DIRS = frozenset(
    {
        ".git",
        ".tmp",
        "Cache",
        "acp-prompt-attachments",
        "acp-sessions",
        "ai-tracking",
        "archived_sessions",
        "attachments",
        "backups",
        "cache",
        "chats",
        "downloads",
        "extensions",
        "file-history",
        "history",
        "installed-plugins",
        "instances",
        "log",
        "logs",
        "memory-v2",
        "node_modules",
        "paste-cache",
        "plugins",
        "processes",
        "session-env",
        "session-state",
        "sessions",
        "shell-snapshots",
        "shell_snapshots",
        "sqlite",
        "telemetry",
        "tmp",
        "versions",
    }
)

JETBRAINS_PROCESS_HINTS: dict[str, tuple[str, ...]] = {
    "clion": ("clion",),
    "goland": ("goland",),
    "intellijidea": ("idea", "intellij"),
    "pycharm": ("pycharm",),
    "webstorm": ("webstorm",),
    "rustrover": ("rustrover",),
    "rider": ("rider",),
    "datagrip": ("datagrip",),
    "phpstorm": ("phpstorm",),
    "rubymine": ("rubymine",),
    "androidstudio": ("studio", "android studio"),
    "fleet": ("fleet",),
}

WIRE_KNOWN_PROVIDERS = frozenset(
    {"claude", "opencode", "codex", "junie", "gemini", "grok", "copilot"}
)

SHARED_SKILLS_ROOT = "~/.agents/skills"
SKILL_ROOTS = {
    "claude": ("~/.claude/skills",),
    "codex": (SHARED_SKILLS_ROOT,),
    "copilot": ("~/.copilot/skills", SHARED_SKILLS_ROOT),
    "cursor": ("~/.cursor/skills",),
    "gemini": ("~/.gemini/skills", SHARED_SKILLS_ROOT),
    "grok": ("~/.grok/skills", "~/.claude/skills", SHARED_SKILLS_ROOT),
    "junie": ("~/.junie/skills", SHARED_SKILLS_ROOT),
    "opencode": ("$XDG_CONFIG_HOME/opencode/skills", "~/.claude/skills", SHARED_SKILLS_ROOT),
}


class ParseError(Exception):
    """Raised when a local provider config file cannot be parsed."""


@dataclass
class Env:
    """Injectable host environment for cross-platform execution and isolated testing."""

    home: Path
    xdg_config_home: Path
    system: str
    which: Callable[[str], Optional[str]] = shutil.which
    running_processes: Optional[list[str]] = None

    @classmethod
    def current(cls) -> "Env":
        home = Path.home()
        xdg_raw = os.environ.get("XDG_CONFIG_HOME")
        xdg = Path(xdg_raw).expanduser() if xdg_raw else home / ".config"
        return cls(home=home, xdg_config_home=xdg, system=platform.system())

    def jetbrains_root(self) -> Path:
        if self.system == "Darwin":
            return self.home / "Library" / "Application Support" / "JetBrains"
        return self.xdg_config_home / "JetBrains"

    def claude_desktop_config(self) -> Path:
        if self.system == "Darwin":
            return self.home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
        return self.xdg_config_home / "Claude" / "claude_desktop_config.json"

    def opencode_config(self) -> Path:
        config_dir = self.xdg_config_home / "opencode"
        jsonc_path = config_dir / "opencode.jsonc"
        json_path = config_dir / "opencode.json"
        if jsonc_path.exists() or not json_path.exists():
            return jsonc_path
        return json_path

    def get_running_processes(self) -> Optional[list[str]]:
        if self.running_processes is not None:
            return self.running_processes
        try:
            proc = subprocess.run(
                ["ps", "-ww", "-eo", "comm=,args="],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=3,
                check=False,
            )
            if proc.returncode or not proc.stdout.strip():
                return None
            lines = [line.strip().lower() for line in proc.stdout.splitlines() if line.strip()]
        except (OSError, subprocess.SubprocessError):
            return None
        self.running_processes = lines
        return lines


@dataclass
class McpServerInfo:
    """Sanitized metadata for a single configured MCP server (never holds secrets)."""

    name: str
    enabled: bool = True
    transport: str = "unknown"  # stdio | remote | jetbrains-toggle | unknown
    command: Optional[str] = None
    command_ok: Optional[bool] = None
    command_detail: Optional[str] = None


@dataclass
class ProviderReport:
    """Audit report for one detected AI agent provider or JetBrains IDE."""

    id: str
    kind: str  # cli | desktop | jetbrains
    detected: bool = True
    config_path: Optional[str] = None
    config_exists: bool = False
    mcp_servers: list[McpServerInfo] = field(default_factory=list)
    parse_error: Optional[str] = None
    ide_running: Optional[bool] = None
    ide_process_status: Optional[str] = None


@dataclass
class Finding:
    """A single actionable triage finding."""

    severity: str  # error | warning
    category: str  # mcp | jetbrains | instructions | symlink | hook | parse | skill
    provider: str
    message: str


@dataclass
class SkillLocation:
    status: str
    skills: list[str] = field(default_factory=list)


@dataclass
class SkillInventory:
    locations: dict[str, SkillLocation]
    providers: dict[str, tuple[str, ...]]
    expected: dict[str, list[str]]
    upstream: dict[str, str] = field(default_factory=dict)


def check_skill_upstream(inventory: SkillInventory) -> list[Finding]:
    """Compare pinned package trees with the default branch in one read-only request."""
    manifest = Path(__file__).resolve().parents[1] / "skills/vendor/mattpocock/source.json"
    url = "https://api.github.com/repos/mattpocock/skills/git/trees/HEAD?recursive=1"
    try:
        pins = json.loads(manifest.read_bytes())["trees"]
        if not isinstance(pins, dict) or not pins:
            raise ValueError
        with urllib.request.urlopen(url, timeout=10) as response:
            snapshot = json.load(response)
        if snapshot["truncated"] is not False or not isinstance(snapshot["tree"], list):
            raise ValueError
        current = {item["path"]: item["sha"] for item in snapshot["tree"] if item["type"] == "tree"}
    except (OSError, HTTPException, ValueError, KeyError, TypeError):
        return [Finding("warning", "skill", "mattpocock", "upstream check unavailable or incomplete")]

    findings = []
    for path, sha in pins.items():
        name = Path(path).name
        status = "current"
        if path not in current:
            status = "missing upstream"
        elif current[path] != sha:
            status = "changed upstream"
        inventory.upstream[name] = status
        if status != "current":
            findings.append(Finding("warning", "skill", "mattpocock", f"{name}: {status}"))
    return findings


# --- JSONC / TOML / XML parsers -------------------------------------------


def strip_jsonc(text: str) -> str:
    """Remove JSONC comments and trailing commas without touching string contents."""
    without_comments: list[str] = []
    in_string = False
    escaped = False
    in_line_comment = False
    in_block_comment = False
    index = 0

    while index < len(text):
        char = text[index]
        following = text[index + 1] if index + 1 < len(text) else ""

        if in_line_comment:
            if char in "\r\n":
                in_line_comment = False
                without_comments.append(char)
            else:
                without_comments.append(" ")
            index += 1
            continue

        if in_block_comment:
            if char == "*" and following == "/":
                without_comments.extend("  ")
                in_block_comment = False
                index += 2
                continue
            without_comments.append(char if char in "\r\n" else " ")
            index += 1
            continue

        if in_string:
            without_comments.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            index += 1
            continue

        if char == '"':
            in_string = True
            without_comments.append(char)
            index += 1
        elif char == "/" and following == "/":
            without_comments.extend("  ")
            in_line_comment = True
            index += 2
        elif char == "/" and following == "*":
            without_comments.extend("  ")
            in_block_comment = True
            index += 2
        else:
            without_comments.append(char)
            index += 1

    if in_string or in_block_comment:
        raise ParseError("unterminated string or block comment")

    source = "".join(without_comments)
    result: list[str] = []
    in_string = False
    escaped = False
    for index, char in enumerate(source):
        if in_string:
            result.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue

        if char == '"':
            in_string = True
            result.append(char)
        elif char == ",":
            lookahead = index + 1
            while lookahead < len(source) and source[lookahead].isspace():
                lookahead += 1
            if lookahead < len(source) and source[lookahead] in "}]":
                continue
            result.append(char)
        else:
            result.append(char)

    return "".join(result)


def load_json_file(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as error:
        raise ParseError("cannot read UTF-8 config") from error
    try:
        parsed = json.loads(strip_jsonc(raw))
    except (ValueError, RecursionError) as error:
        raise ParseError("invalid JSON") from error
    if not isinstance(parsed, dict):
        raise ParseError("top-level JSON value must be an object")
    return parsed


def _parse_codex_toml_fallback(text: str) -> dict[str, dict[str, Any]]:
    """Minimal Python 3.9/3.10 fallback for [mcp_servers.<name>] tables."""
    servers: dict[str, dict[str, Any]] = {}
    current_server: Optional[str] = None
    in_subtable = False

    header_re = re.compile(r"^\s*\[([^\[\]]+)\]\s*(?:#.*)?$")
    kv_re = re.compile(r"^\s*([A-Za-z0-9_-]+)\s*=\s*(.+?)\s*$")

    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("[["):
            current_server = None
            continue
        header_match = header_re.match(line)
        if header_match:
            section = header_match.group(1).strip()
            if section.startswith("mcp_servers."):
                rest = section[len("mcp_servers.") :]
                match = re.fullmatch(r"""("[^"]+"|'[^']+'|[\w-]+)\s*(\..+)?""", rest)
                if not match:
                    raise ParseError("unsupported MCP table name")
                current_server = match[1].strip('"').strip("'")
                servers.setdefault(current_server, {})
                in_subtable = bool(match[2])
            else:
                current_server = None
                in_subtable = False
            continue

        if current_server is None or in_subtable:
            continue

        kv_match = kv_re.match(line)
        if not kv_match:
            continue
        key, raw_value = kv_match.group(1), kv_match.group(2)
        if key not in ("command", "url", "enabled"):
            continue
        # Strip inline comment outside quotes.
        if raw_value.startswith(('"', "'")):
            quote = raw_value[0]
            end = raw_value.find(quote, 1)
            value: Any = raw_value[1:end] if end != -1 else raw_value.strip(quote)
        else:
            cleaned = raw_value.split("#", 1)[0].strip().lower()
            if cleaned == "true":
                value = True
            elif cleaned == "false":
                value = False
            else:
                value = cleaned
        servers[current_server][key] = value

    return servers


def load_codex_mcp_servers(path: Path) -> dict[str, dict[str, Any]]:
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as error:
        raise ParseError("cannot read UTF-8 config") from error
    if not raw.strip():
        return {}
    if tomllib is not None:
        try:
            data = tomllib.loads(raw)
        except Exception as error:  # tomllib.TOMLDecodeError
            raise ParseError("invalid TOML") from error
        return data.get("mcp_servers", {})
    return _parse_codex_toml_fallback(raw)


def load_jetbrains_mcp_xml(path: Path) -> list[McpServerInfo]:
    try:
        tree = ET.parse(path)
    except (ET.ParseError, OSError, LookupError, ValueError) as error:
        raise ParseError("cannot parse XML") from error
    root = tree.getroot()
    servers: list[McpServerInfo] = []
    for props in root.findall(".//McpServerConfigurationProperties"):
        options: dict[str, str] = {}
        for opt in props.findall("option"):
            opt_name = opt.attrib.get("name")
            opt_value = opt.attrib.get("value")
            if opt_name is not None and opt_value is not None:
                options[opt_name] = opt_value
        name = options.get("name")
        if not name:
            continue
        enabled_raw = options.get("enabled", "true").strip().lower()
        if enabled_raw not in ("true", "false"):
            raise ParseError("expected boolean JetBrains MCP switch")
        if not name.isprintable() or "://" in name:
            raise ParseError("invalid MCP server name")
        enabled = enabled_raw != "false"
        servers.append(
            McpServerInfo(
                name=name,
                enabled=enabled,
                transport="jetbrains-toggle",
            )
        )
    return servers


# --- Command & process checks ---------------------------------------------


def check_command_executable(command: str, env: Env) -> tuple[bool, str]:
    """Verify whether a stdio MCP server command resolves to an executable."""
    # Commands and resolved paths can contain inline credentials. Report status only.
    if not command or "\x00" in command:
        return False, "invalid executable name"
    expanded = command.replace("$HOME", str(env.home)).replace("${HOME}", str(env.home))
    if expanded.startswith("~/"):
        expanded = str(env.home) + expanded[1:]
    try:
        if "/" in expanded:
            target = Path(expanded)
            if not target.is_file() or not os.access(target, os.X_OK):
                return False, "missing or not executable"
        elif env.which(expanded) is None:
            return False, "not on PATH"
    except (OSError, ValueError):
        return False, "invalid executable path"
    return True, "executable"


def _ide_process_status(ide_dir_name: str, env: Env) -> str:
    """A process snapshot can establish a match, never that XML is safe to edit."""
    lower = ide_dir_name.lower()
    hints: tuple[str, ...] = ()
    for prefix, patterns in JETBRAINS_PROCESS_HINTS.items():
        if lower.startswith(prefix):
            hints = patterns
            break
    processes = env.get_running_processes()
    if processes is None:
        return "unknown"
    for proc_line in processes:
        line = proc_line.strip().lower()
        if not line:
            continue
        executable = Path(line.split(maxsplit=1)[0]).name
        if (
            executable.removesuffix(".sh").removesuffix("64") in hints
            or any(f"-didea.platform.prefix={hint}" in line for hint in hints)
            or any(f"/contents/macos/{hint}" in line for hint in hints)
            or f"-didea.paths.selector={lower}" in line
        ):
            return "running"
    return "no_match" if hints else "unknown"


def is_jetbrains_ide_running(ide_dir_name: str, env: Env) -> Optional[bool]:
    return True if _ide_process_status(ide_dir_name, env) == "running" else None


# --- Provider inspection ---------------------------------------------------


def _server_table(value: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(value, dict) or any(not isinstance(v, dict) for v in value.values()):
        raise ParseError("expected an object mapping MCP names to server configurations")
    for name, cfg in value.items():
        if not name.isprintable() or "://" in name:
            raise ParseError("invalid MCP server name")
        for key in ("enabled", "disabled"):
            if key in cfg and not isinstance(cfg[key], bool):
                raise ParseError("expected boolean MCP switch")
    return value


def _extract_standard_mcp(raw_servers: Any, env: Env) -> list[McpServerInfo]:
    result: list[McpServerInfo] = []
    for name, cfg in sorted(_server_table(raw_servers).items()):
        enabled = cfg.get("enabled", True) is not False and cfg.get("disabled", False) is not True
        command = cfg.get("command")
        url = cfg.get("url") or cfg.get("serverUrl") or cfg.get("httpUrl")
        if "command" in cfg and (not isinstance(command, str) or not command.strip()):
            raise ParseError("expected a nonempty MCP command")
        if isinstance(command, str):
            ok, detail = check_command_executable(command.strip(), env)
            result.append(
                McpServerInfo(
                    name=name,
                    enabled=enabled,
                    transport="stdio",
                    command_ok=ok,
                    command_detail=detail,
                )
            )
        elif isinstance(url, str) and url.strip():
            result.append(McpServerInfo(name=name, enabled=enabled, transport="remote"))
        else:
            result.append(McpServerInfo(name=name, enabled=enabled, transport="unknown"))
    return result


def _extract_opencode_mcp(raw_servers: Any, env: Env) -> list[McpServerInfo]:
    result: list[McpServerInfo] = []
    for name, cfg in sorted(_server_table(raw_servers).items()):
        enabled = cfg.get("enabled", True) is not False
        mcp_type = str(cfg.get("type", "")).lower()
        cmd = cfg.get("command")
        if isinstance(cmd, list):
            cmd = cmd[0] if cmd else None
        if "command" in cfg or mcp_type == "local":
            if not isinstance(cmd, str) or not cmd.strip():
                raise ParseError("expected a nonempty local MCP command")
            ok, detail = check_command_executable(cmd.strip(), env)
            result.append(
                McpServerInfo(
                    name=name,
                    enabled=enabled,
                    transport="stdio",
                    command_ok=ok,
                    command_detail=detail,
                )
            )
        elif mcp_type == "remote" or isinstance(cfg.get("url"), str):
            result.append(McpServerInfo(name=name, enabled=enabled, transport="remote"))
        else:
            result.append(McpServerInfo(name=name, enabled=enabled, transport="unknown"))
    return result


def _selected(pid: str, only: Optional[set[str]]) -> bool:
    return only is None or pid in only or ("jetbrains" in only and pid.startswith("jetbrains:"))


def _jetbrains_dirs(env: Env, only: Optional[set[str]]) -> list[Path]:
    if only is not None and not any(p == "jetbrains" or p.startswith("jetbrains:") for p in only):
        return []
    root = env.jetbrains_root()
    if not root.is_dir():
        return []
    return [p for p in sorted(root.iterdir()) if _selected(f"jetbrains:{p.name}", only)]


def detect_and_inspect_providers(env: Env, only: Optional[set[str]] = None) -> list[ProviderReport]:
    reports: list[ProviderReport] = []

    def want(pid: str) -> bool:
        return _selected(pid, only)

    # 1. Claude Code
    if want("claude"):
        cfg_path = env.home / ".claude.json"
        if env.which("claude") or (env.home / ".claude").exists() or cfg_path.exists():
            rep = ProviderReport(
                id="claude",
                kind="cli",
                config_path=str(cfg_path),
                config_exists=cfg_path.exists(),
            )
            if cfg_path.exists():
                try:
                    data = load_json_file(cfg_path)
                    rep.mcp_servers = _extract_standard_mcp(data.get("mcpServers", {}), env)
                except ParseError as err:
                    rep.parse_error = str(err)
            reports.append(rep)

    # 2. Claude Desktop
    if want("claude-desktop"):
        cfg_path = env.claude_desktop_config()
        if cfg_path.exists() or cfg_path.parent.exists():
            rep = ProviderReport(
                id="claude-desktop",
                kind="desktop",
                config_path=str(cfg_path),
                config_exists=cfg_path.exists(),
            )
            if cfg_path.exists():
                try:
                    data = load_json_file(cfg_path)
                    rep.mcp_servers = _extract_standard_mcp(data.get("mcpServers", {}), env)
                except ParseError as err:
                    rep.parse_error = str(err)
            reports.append(rep)

    # 3. Cursor
    if want("cursor"):
        cfg_path = env.home / ".cursor" / "mcp.json"
        if env.which("cursor") or env.which("cursor-agent") or (env.home / ".cursor").exists():
            rep = ProviderReport(
                id="cursor",
                kind="desktop",
                config_path=str(cfg_path),
                config_exists=cfg_path.exists(),
            )
            if cfg_path.exists():
                try:
                    data = load_json_file(cfg_path)
                    rep.mcp_servers = _extract_standard_mcp(data.get("mcpServers", {}), env)
                except ParseError as err:
                    rep.parse_error = str(err)
            reports.append(rep)

    # 4. Junie
    if want("junie"):
        cfg_path = env.home / ".junie" / "mcp" / "mcp.json"
        if env.which("junie") or (env.home / ".junie").exists():
            rep = ProviderReport(
                id="junie",
                kind="cli",
                config_path=str(cfg_path),
                config_exists=cfg_path.exists(),
            )
            if cfg_path.exists():
                try:
                    data = load_json_file(cfg_path)
                    rep.mcp_servers = _extract_standard_mcp(data.get("mcpServers", {}), env)
                except ParseError as err:
                    rep.parse_error = str(err)
            reports.append(rep)

    # 5. OpenCode
    if want("opencode"):
        cfg_path = env.opencode_config()
        if env.which("opencode") or cfg_path.parent.exists():
            rep = ProviderReport(
                id="opencode",
                kind="cli",
                config_path=str(cfg_path),
                config_exists=cfg_path.exists(),
            )
            if cfg_path.exists():
                try:
                    data = load_json_file(cfg_path)
                    rep.mcp_servers = _extract_opencode_mcp(data.get("mcp", {}), env)
                except ParseError as err:
                    rep.parse_error = str(err)
            reports.append(rep)

    # 6. Codex CLI
    if want("codex"):
        cfg_path = env.home / ".codex" / "config.toml"
        if env.which("codex") or (env.home / ".codex").exists():
            rep = ProviderReport(
                id="codex",
                kind="cli",
                config_path=str(cfg_path),
                config_exists=cfg_path.exists(),
            )
            if cfg_path.exists():
                try:
                    raw_servers = load_codex_mcp_servers(cfg_path)
                    rep.mcp_servers = _extract_standard_mcp(raw_servers, env)
                except ParseError as err:
                    rep.parse_error = str(err)
            reports.append(rep)

    # 7. Gemini CLI
    if want("gemini"):
        cfg_path = env.home / ".gemini" / "settings.json"
        if env.which("gemini") or (env.home / ".gemini").exists():
            rep = ProviderReport(
                id="gemini",
                kind="cli",
                config_path=str(cfg_path),
                config_exists=cfg_path.exists(),
            )
            if cfg_path.exists():
                try:
                    data = load_json_file(cfg_path)
                    rep.mcp_servers = _extract_standard_mcp(data.get("mcpServers", {}), env)
                except ParseError as err:
                    rep.parse_error = str(err)
            reports.append(rep)

    # 8. GitHub Copilot CLI
    if want("copilot"):
        cfg_path = env.home / ".copilot" / "mcp-config.json"
        if env.which("copilot") or env.which("gh-copilot") or (env.home / ".copilot").exists():
            rep = ProviderReport(
                id="copilot",
                kind="cli",
                config_path=str(cfg_path),
                config_exists=cfg_path.exists(),
            )
            if cfg_path.exists():
                try:
                    data = load_json_file(cfg_path)
                    rep.mcp_servers = _extract_standard_mcp(data.get("mcpServers", {}), env)
                except ParseError as err:
                    rep.parse_error = str(err)
            reports.append(rep)

    # 9. Grok CLI
    if want("grok"):
        if env.which("grok") or (env.home / ".grok").exists():
            reports.append(
                ProviderReport(
                    id="grok",
                    kind="cli",
                    config_path=str(env.home / ".grok"),
                    config_exists=(env.home / ".grok").exists(),
                )
            )

    # 10. JetBrains IDEs
    try:
        ide_dirs = _jetbrains_dirs(env, only)
    except OSError:
        reports.append(ProviderReport(
            id="jetbrains", kind="jetbrains", config_path=str(env.jetbrains_root()),
            parse_error="cannot list IDE directories",
        ))
        return reports
    for ide_dir in ide_dirs:
        if not ide_dir.is_dir():
            continue
        xml_path = ide_dir / "options" / "llm.mcpServers.xml"
        if not xml_path.exists():
            continue
        pid = f"jetbrains:{ide_dir.name}"
        status = _ide_process_status(ide_dir.name, env)
        rep = ProviderReport(
            id=pid,
            kind="jetbrains",
            config_path=str(xml_path),
            config_exists=True,
            ide_running=True if status == "running" else None,
            ide_process_status=status,
        )
        try:
            rep.mcp_servers = load_jetbrains_mcp_xml(xml_path)
        except ParseError as err:
            rep.parse_error = str(err)
        reports.append(rep)
    return reports


# --- Symlink, hook, and personal-instructions audits -----------------------


def scan_broken_symlinks(
    env: Env, max_depth: int = 4, only: Optional[set[str]] = None
) -> list[tuple[str, Path]]:
    """Return list of (provider_label, link_path) for broken symlinks."""
    roots: list[tuple[str, Path]] = [
        ("claude", env.home / ".claude"),
        ("claude", env.home / ".claude.json"),
        ("claude-desktop", env.claude_desktop_config().parent),
        ("cursor", env.home / ".cursor"),
        ("junie", env.home / ".junie"),
        ("codex", env.home / ".codex"),
        ("gemini", env.home / ".gemini"),
        ("copilot", env.home / ".copilot"),
        ("grok", env.home / ".grok"),
        ("agents", env.home / ".agents"),
        ("opencode", env.xdg_config_home / "opencode"),
    ]
    try:
        for ide_dir in _jetbrains_dirs(env, only):
            roots.append((f"jetbrains:{ide_dir.name}", ide_dir / "options"))
    except OSError:
        pass  # Provider discovery reports inaccessible IDE directories.

    broken: list[tuple[str, Path]] = []
    for label, root in roots:
        if not _selected(label, only):
            continue
        if root.is_symlink() and not root.exists():
            broken.append((label, root))
        elif root.is_dir():
            _walk_symlinks(label, root, 0, max_depth, broken)
    return broken


def _walk_symlinks(
    label: str,
    directory: Path,
    depth: int,
    max_depth: int,
    broken: list[tuple[str, Path]],
) -> None:
    if depth > max_depth:
        return
    try:
        entries = list(directory.iterdir())
    except OSError:
        return
    for entry in entries:
        if entry.is_symlink():
            if not entry.exists():
                broken.append((label, entry))
            continue
        if entry.is_dir() and entry.name not in SKIP_SYMLINK_DIRS:
            _walk_symlinks(label, entry, depth + 1, max_depth, broken)


def audit_skills(
    env: Env,
    provider_ids: set[str],
    only: Optional[set[str]],
    policy: dict[str, list[str]],
    show_names: bool,
) -> tuple[SkillInventory, list[Finding], set[Path]]:
    """Inspect direct user-level skill packages without reading their contents."""
    selected_ids = provider_ids | policy.keys()
    providers = {
        pid: roots for pid, roots in SKILL_ROOTS.items()
        if pid in selected_ids and _selected(pid, only)
    }
    roots = dict.fromkeys(
        root for locations in providers.values() for root in locations
    )
    if providers or _selected("agents", only):
        roots = dict.fromkeys([SHARED_SKILLS_ROOT, *roots])
    inventory = SkillInventory({}, providers, {})
    findings: list[Finding] = []
    broken_links: set[Path] = set()
    aliases: dict[str, str] = {}
    packages: dict[str, dict[str, Path]] = {}

    def label(name: str) -> str:
        if show_names and name.isprintable():
            return name
        prefix = "<skill-" if show_names else "skill-"
        suffix = ">" if show_names else ""
        return aliases.setdefault(name, f"{prefix}{len(aliases) + 1}{suffix}")

    def inspect(path: Path, owner: str, display: str) -> tuple[str, Optional[int]]:
        linked = path.is_symlink()
        try:
            return "present", path.stat().st_mode
        except OSError as err:
            if err.errno in {errno.ENOENT, errno.ENOTDIR, errno.ELOOP}:
                if linked:
                    broken_links.add(path)
                    findings.append(Finding("error", "skill", owner, f"broken link at {display}"))
                    return "broken", None
                if err.errno != errno.ELOOP:
                    return "missing", None
            findings.append(Finding("error", "skill", owner, f"cannot inspect {display}"))
            return "unreadable", None

    for root in roots:
        owner = "agents" if root == SHARED_SKILLS_ROOT else next(
            pid for pid, locations in providers.items() if root in locations
        )
        path = (env.home / root[2:] if root.startswith("~/")
                else env.xdg_config_home / root.split("/", 1)[1])
        packages[root] = {}
        status, mode = inspect(path, owner, root)
        location = inventory.locations[root] = SkillLocation(status)
        if mode is None:
            continue
        if not stat.S_ISDIR(mode):
            location.status = "invalid"
            findings.append(Finding("error", "skill", owner, f"{root} is not a directory"))
            continue
        try:
            entries = sorted(path.iterdir())
        except OSError:
            location.status = "unreadable"
            findings.append(Finding("error", "skill", owner, f"cannot list {root}"))
            continue
        for entry in entries:
            if entry.name.startswith(".") or (root == "~/.claude/skills" and entry.name == "synced"):
                continue
            display = f"{root}/{label(entry.name)}"
            _, entry_mode = inspect(entry, owner, display)
            if entry_mode is None or not stat.S_ISDIR(entry_mode):
                continue
            skill_file = entry / "SKILL.md"
            file_status, file_mode = inspect(skill_file, owner, f"{display}/SKILL.md")
            if file_status == "missing" or (file_mode is not None and not stat.S_ISREG(file_mode)):
                findings.append(Finding("warning", "skill", owner, f"{display} is missing a regular SKILL.md"))
            elif file_mode is not None:
                try:
                    packages[root][entry.name] = entry.resolve(strict=True)
                except (OSError, RuntimeError):
                    findings.append(Finding("error", "skill", owner, f"cannot resolve {display}"))
        location.skills = [label(name) for name in packages[root]]

    for pid, locations in providers.items():
        visible: dict[str, dict[Path, str]] = {}
        for root in locations:
            for name, target in packages[root].items():
                visible.setdefault(name, {}).setdefault(target, root)
        for name, copies in sorted(visible.items()):
            if len(copies) > 1:
                findings.append(Finding(
                    "warning", "skill", pid,
                    f"name collision for {label(name)} across {', '.join(copies.values())}",
                ))
        if pid not in policy:
            continue
        inventory.expected[pid] = [label(name) for name in policy[pid]]
        for name in policy[pid]:
            if name not in packages[SHARED_SKILLS_ROOT]:
                findings.append(Finding(
                    "warning", "skill", pid,
                    f"expected skill {label(name)} missing from {SHARED_SKILLS_ROOT}",
                ))
            if name not in visible and locations != (SHARED_SKILLS_ROOT,):
                findings.append(Finding(
                    "warning", "skill", pid,
                    f"expected skill {label(name)} missing from provider locations",
                ))

    return inventory, findings, broken_links


SHELL_BUILTINS = frozenset(
    {
        ":",
        ".",
        "[",
        "cd",
        "command",
        "echo",
        "eval",
        "exec",
        "export",
        "false",
        "if",
        "printf",
        "set",
        "source",
        "test",
        "true",
        "unset",
    }
)


def _extract_hook_executable(command_str: str) -> Optional[str]:
    """Extract the primary executable or script path from a hook command string."""
    stripped = command_str.strip()
    if not stripped:
        return None
    try:
        tokens = shlex.split(stripped)
    except ValueError:
        tokens = stripped.split()
    if not tokens:
        return None
    # Unwrap `sh -c "..."` / `bash -c "..."` to check the inner command when possible.
    if tokens[0] in ("sh", "/bin/sh", "bash", "/bin/bash") and len(tokens) >= 3 and tokens[1] == "-c":
        inner = tokens[2].strip()
        try:
            inner_tokens = shlex.split(inner)
        except ValueError:
            inner_tokens = inner.split()
        if inner_tokens:
            candidate = inner_tokens[0]
            if candidate in SHELL_BUILTINS or "=" in candidate:
                return None
            return candidate
    if tokens[0] in SHELL_BUILTINS or "=" in tokens[0]:
        return None
    return tokens[0]


def audit_hooks(env: Env, only: Optional[set[str]] = None) -> list[Finding]:
    findings: list[Finding] = []
    hook_files: list[tuple[str, Path]] = []
    if only is None or "junie" in only:
        hook_files.append(("junie", env.home / ".junie" / "config.json"))
    if only is None or "claude" in only:
        hook_files.append(("claude", env.home / ".claude" / "settings.json"))

    for provider, path in hook_files:
        if not path.exists():
            continue
        try:
            data = load_json_file(path)
        except ParseError as err:
            findings.append(
                Finding("error", "parse", provider, f"cannot parse hook config: {err}")
            )
            continue
        hooks = data.get("hooks")
        if not isinstance(hooks, dict):
            continue
        for groups in hooks.values():
            if not isinstance(groups, list):
                continue
            for group in groups:
                if not isinstance(group, dict):
                    continue
                inner_hooks = group.get("hooks")
                if not isinstance(inner_hooks, list):
                    continue
                for hook in inner_hooks:
                    if not isinstance(hook, dict) or hook.get("type") != "command":
                        continue
                    cmd = hook.get("command")
                    if not isinstance(cmd, str) or not cmd.strip():
                        findings.append(Finding("error", "hook", provider, "invalid hook command"))
                        continue
                    executable = _extract_hook_executable(cmd)
                    if not executable:
                        continue
                    ok, detail = check_command_executable(executable, env)
                    if not ok:
                        findings.append(
                            Finding(
                                "error",
                                "hook",
                                provider,
                                f"hook command failed check ({detail})",
                            )
                        )
    return findings


def run_personal_instructions_check(
    script_dir: Path,
    source: Optional[str],
    only: Optional[set[str]],
) -> tuple[Optional[bool], list[str]]:
    """Run sibling wire-personal-instructions.py --check if present."""
    wire_script = script_dir / "wire-personal-instructions.py"

    cmd = [sys.executable, str(wire_script), "--check"]
    if source:
        cmd.extend(["--source", source])
    if only is not None:
        wire_subset = sorted(only & WIRE_KNOWN_PROVIDERS)
        if not wire_subset:
            return None, ["skipped (no personal-instructions providers in --only)"]
        cmd.extend(["--only", ",".join(wire_subset)])
    if not wire_script.exists():
        return False, ["error: missing wire-personal-instructions.py"]

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15, check=False)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return False, ["error: failed to run wire-personal-instructions.py"]

    # Do not forward arbitrary config diagnostics or source paths.
    lines = []
    for line in proc.stdout.splitlines():
        provider, _, status = line.strip().partition(" ")
        if provider in WIRE_KNOWN_PROVIDERS:
            state = "ok" if status.strip().startswith("ok (") else "not wired or check failed"
            lines.append(f"{provider}: {state}")
        elif provider == "directory-aliases":
            state = "ok" if status.startswith("ok (") else "missing or conflicting aliases"
            lines.append(f"directory aliases (~/.ai, ~/.agent, ~/.agents): {state}")
        elif provider == "repo-skill" and not status.startswith("ok ("):
            note = "repository skill links: missing or conflicting links (run wiring check locally)"
            if note not in lines:
                lines.append(note)
        elif provider == "shared-skill" and not status.startswith("ok ("):
            note = "shared skill links: missing or conflicting links (run wiring check locally)"
            if note not in lines:
                lines.append(note)
        elif re.fullmatch(r"\d+/\d+ detected providers wired", line):
            lines.append(line)
    if proc.returncode and not lines:
        lines.append("error: source not found" if "error: source not found:" in proc.stderr
                     else "error: personal instructions check failed")
    return proc.returncode == 0, lines


# --- Parity & triage evaluation -------------------------------------------


def evaluate_findings(
    reports: list[ProviderReport],
    broken_symlinks: list[tuple[str, Path]],
    hook_findings: list[Finding],
    instructions_ok: Optional[bool],
    instructions_lines: list[str],
    canonical: Optional[str],
) -> tuple[list[Finding], list[str]]:
    """Evaluate all provider reports and return (findings, baseline_mcp_servers)."""
    findings: list[Finding] = []

    # 1. Personal instructions
    if instructions_ok is False:
        detail = next(
            (ln for ln in instructions_lines if "not wired" in ln or "missing" in ln or "error:" in ln),
            "one or more providers are not wired (run scripts/wire-personal-instructions.py)",
        )
        findings.append(Finding("error", "instructions", "personal-instructions", detail.strip()))

    # 2. Parse errors, binary health, and disabled servers
    for rep in reports:
        if rep.kind == "jetbrains" and rep.ide_process_status == "unknown" and not rep.parse_error:
            findings.append(Finding(
                "warning", "jetbrains", rep.id,
                "IDE status unknown. Verify the IDE is closed before editing XML.",
            ))
        if rep.parse_error:
            findings.append(
                Finding("error", "parse", rep.id, f"{rep.config_path}: {rep.parse_error}")
            )
            continue

        for srv in rep.mcp_servers:
            if srv.enabled and srv.transport == "unknown":
                findings.append(Finding(
                    "warning", "mcp", rep.id, f"MCP '{srv.name}' transport could not be verified",
                ))
            if srv.transport == "stdio" and srv.command_ok is False:
                findings.append(
                    Finding(
                        "error",
                        "mcp",
                        rep.id,
                        f"MCP '{srv.name}' command invalid ({srv.command_detail})",
                    )
                )
            if not srv.enabled:
                if rep.kind == "jetbrains":
                    running_note = (
                        " — IDE is currently running; toggle in IDE settings or quit IDE before editing XML"
                        if rep.ide_running
                        else ""
                    )
                    findings.append(
                        Finding(
                            "error",
                            "jetbrains",
                            rep.id,
                            f"MCP '{srv.name}' is disabled in llm.mcpServers.xml{running_note}",
                        )
                    )
                else:
                    findings.append(
                        Finding(
                            "warning",
                            "mcp",
                            rep.id,
                            f"MCP '{srv.name}' is disabled in {rep.config_path}",
                        )
                    )

    # 3. MCP parity across full-config providers (exclude jetbrains toggle-only & grok)
    mcp_capable = [
        rep
        for rep in reports
        if rep.kind in ("cli", "desktop") and rep.id != "grok" and rep.parse_error is None
    ]

    baseline: list[str] = []
    if canonical is not None:
        ref = next((rep for rep in mcp_capable if rep.id == canonical), None)
        if ref is None or not ref.config_exists:
            findings.append(
                Finding(
                    "error",
                    "mcp",
                    canonical,
                    f"--canonical provider '{canonical}' was not detected or has no MCP config",
                )
            )
        else:
            baseline = sorted({srv.name for srv in ref.mcp_servers if srv.enabled})
    else:
        counts: dict[str, int] = {}
        for rep in mcp_capable:
            for srv in rep.mcp_servers:
                if srv.enabled:
                    counts[srv.name] = counts.get(srv.name, 0) + 1
        baseline = sorted(name for name, count in counts.items() if count * 2 > len(mcp_capable))

    if baseline:
        baseline_set = set(baseline)
        for rep in mcp_capable:
            configured = {srv.name for srv in rep.mcp_servers}
            missing = sorted(baseline_set - configured)
            if missing:
                findings.append(
                    Finding(
                        "warning",
                        "mcp",
                        rep.id,
                        f"missing shared MCP server(s): {', '.join(missing)}",
                    )
                )

    # 4. Broken symlinks
    for index, (label, _) in enumerate(broken_symlinks, 1):
        findings.append(
            Finding(
                "error",
                "symlink",
                label,
                f"broken symlink #{index}",
            )
        )

    # 5. Hook findings
    findings.extend(hook_findings)

    return findings, baseline


# --- Rendering -------------------------------------------------------------


def render_human(
    env: Env,
    reports: list[ProviderReport],
    baseline: list[str],
    instructions_ok: Optional[bool],
    instructions_lines: list[str],
    findings: list[Finding],
    skills: SkillInventory,
) -> str:
    lines: list[str] = []
    os_label = "macOS" if env.system == "Darwin" else env.system
    lines.append(f"AI Agent Provider Audit ({os_label})")
    lines.append("")

    # Section 1: Personal instructions
    if instructions_ok is not None:
        status = "OK" if instructions_ok else "NEEDS FIX"
        lines.append(f"== Personal instructions [{status}] ==")
        for ln in instructions_lines:
            lines.append(f"  {ln}")
        lines.append("")

    # Section 2: Detected providers & MCP matrix
    lines.append(f"== Detected providers ({len(reports)}) & MCP inventory ==")
    if baseline:
        lines.append(f"  Baseline shared MCP servers: {', '.join(baseline)}")
    for rep in reports:
        running_tag = {
            "running": " [IDE RUNNING]",
            "no_match": " [no process match, closure unconfirmed]",
            "unknown": " [IDE status unknown]",
        }.get(rep.ide_process_status, "")
        if rep.parse_error:
            lines.append(f"  {rep.id:<26} PARSE ERROR: {rep.parse_error}{running_tag}")
            continue
        if not rep.mcp_servers:
            note = "no MCP servers configured" if rep.config_exists else "no MCP config file"
            lines.append(f"  {rep.id:<26} {note}{running_tag}")
            continue
        parts: list[str] = []
        for srv in rep.mcp_servers:
            flags: list[str] = []
            if not srv.enabled:
                flags.append("DISABLED")
            if srv.command_ok is False:
                flags.append("BAD-CMD")
            suffix = f" ({','.join(flags)})" if flags else ""
            parts.append(f"{srv.name}{suffix}")
        lines.append(f"  {rep.id:<26} {', '.join(parts)}{running_tag}")
    lines.append("")

    if skills.locations:
        lines.append("== User-level skill inventory ==")
        for root, location in skills.locations.items():
            contents = ", ".join(location.skills) or "empty"
            lines.append(f"  {root}: {contents if location.status == 'present' else location.status}")
        for pid, roots in skills.providers.items():
            expected = ", ".join(skills.expected[pid]) if pid in skills.expected else None
            suffix = "" if expected is None else f" (expected: {expected or 'none'})"
            lines.append(f"  {pid}: {', '.join(roots)}{suffix}")
        lines.append("")

    if skills.upstream:
        lines.append("== Vendored skills vs upstream ==")
        for name, status in skills.upstream.items():
            lines.append(f"  {name}: {status}")
        lines.append("")

    # Section 4: Findings
    errors = [f for f in findings if f.severity == "error"]
    warnings = [f for f in findings if f.severity == "warning"]
    lines.append(f"== Triage findings ({len(errors)} error(s), {len(warnings)} warning(s)) ==")
    if not findings:
        lines.append("  No findings.")
    else:
        for finding in findings:
            tag = "ERROR" if finding.severity == "error" else "WARN "
            lines.append(f"  [{tag}] [{finding.category}] {finding.provider}: {finding.message}")

    return "\n".join(lines) + "\n"


def render_json(
    env: Env,
    reports: list[ProviderReport],
    baseline: list[str],
    instructions_ok: Optional[bool],
    instructions_lines: list[str],
    findings: list[Finding],
    skills: SkillInventory,
) -> str:
    payload = {
        "system": env.system,
        "home": "~",
        "personal_instructions": {
            "checked": instructions_ok is not None,
            "ok": instructions_ok,
            "output": instructions_lines,
        },
        "baseline_mcp_servers": baseline,
        "providers": [asdict(rep) for rep in reports],
        "skills": asdict(skills),
        "findings": [asdict(f) for f in findings],
        "summary": {
            "detected_providers": len(reports),
            "errors": sum(1 for f in findings if f.severity == "error"),
            "warnings": sum(1 for f in findings if f.severity == "warning"),
        },
    }
    return json.dumps(payload, indent=2) + "\n"


# --- CLI -------------------------------------------------------------------


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="emit machine-readable JSON report (never contains secrets)",
    )
    parser.add_argument(
        "--public-server", action="append", default=[],
        help="show this known public server name instead of an alias (repeatable)",
    )
    parser.add_argument(
        "--canonical",
        default=None,
        help="provider ID whose enabled MCP servers define the parity baseline (e.g. cursor, claude)",
    )
    parser.add_argument(
        "--only",
        default=None,
        help="comma-separated provider subset (e.g. claude,cursor,junie,jetbrains)",
    )
    parser.add_argument(
        "--source",
        default=None,
        help="override personal instructions source path passed to wire-personal-instructions.py",
    )
    parser.add_argument(
        "--no-instructions",
        action="store_true",
        help="skip scripts/wire-personal-instructions.py --check",
    )
    parser.add_argument(
        "--skills-policy", type=Path, metavar="FILE",
        help="read expected user-level skill folder names per provider from a JSON file",
    )
    parser.add_argument(
        "--show-skill-names", action="store_true",
        help="show local skill folder names instead of report aliases",
    )
    parser.add_argument(
        "--check-upstream", action="store_true",
        help="compare vendored skill pins with GitHub (read-only, requires network)",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="exit non-zero on warnings (such as MCP parity drift) as well as errors",
    )
    args = parser.parse_args(argv)
    if args.canonical is not None and args.canonical not in WIRE_KNOWN_PROVIDERS | {"cursor", "claude-desktop"}:
        parser.error("unknown canonical provider")
    if args.only is not None:
        known = WIRE_KNOWN_PROVIDERS | {"cursor", "claude-desktop", "jetbrains", "agents"}
        for item in args.only.split(","):
            pid = item.strip()
            if pid not in known and not re.fullmatch(r"jetbrains:[^/]+", pid):
                parser.error("empty or unknown provider in --only")
    args.skill_expectations = {}
    if args.skills_policy is not None:
        try:
            policy = json.loads(args.skills_policy.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            parser.error("--skills-policy must be a readable JSON file")
        if not isinstance(policy, dict):
            parser.error("--skills-policy must map provider IDs to lists of skill folder names")
        for pid, names in policy.items():
            if pid not in SKILL_ROOTS:
                parser.error("--skills-policy contains an unsupported provider ID")
            if not isinstance(names, list) or not all(
                isinstance(name, str) and name.isprintable()
                and not name.startswith(".") and "/" not in name
                for name in names
            ):
                parser.error("--skills-policy expects lists of visible folder names without paths")
            args.skill_expectations[pid] = sorted(set(names))
    return args


def _protect_labels(
    env: Env,
    reports: list[ProviderReport],
    links: list[tuple[str, Path]],
    public: set[str],
) -> list[tuple[str, Path]]:
    """Replace untrusted labels before constructing findings for either renderer."""
    aliases: dict[str, str] = {}
    ide_ids: dict[str, str] = {}
    product = "|".join(JETBRAINS_PROCESS_HINTS)

    def provider_id(pid: str) -> str:
        if not pid.startswith("jetbrains:"):
            return pid
        if re.fullmatch(rf"jetbrains:(?:{product})(?:CE)?20[0-9]{{2}}[.][0-9]{{1,2}}", pid, re.I):
            return pid
        return ide_ids.setdefault(pid, f"jetbrains:ide-{len(ide_ids) + 1}")

    # Keep the mapping one-to-one even if a public name looks like an alias.
    next_id = 1
    for report in reports:
        report.id = provider_id(report.id)
        if report.kind == "jetbrains":
            report.config_path = "options/llm.mcpServers.xml" if report.config_exists else "JetBrains"
        elif report.config_path:
            path = Path(report.config_path)
            if report.id == "opencode" or (report.id == "claude-desktop" and env.system != "Darwin"):
                report.config_path = "$XDG_CONFIG_HOME/" + str(path.relative_to(env.xdg_config_home))
            else:
                report.config_path = "~/" + str(path.relative_to(env.home))
        for server in report.mcp_servers:
            if server.name in public:
                continue
            if server.name not in aliases:
                while f"server-{next_id}" in public:
                    next_id += 1
                aliases[server.name] = f"server-{next_id}"
                next_id += 1
            server.name = aliases[server.name]
    return [(provider_id(label), path) for label, path in links]


def main(argv: Optional[list[str]] = None, env: Optional[Env] = None) -> int:
    args = parse_args(argv)
    runtime_env = env if env is not None else Env.current()

    only: Optional[set[str]] = None
    if args.only:
        only = {item.strip() for item in args.only.split(",") if item.strip()}

    reports = detect_and_inspect_providers(runtime_env, only=only)
    skills, skill_findings, skill_links = audit_skills(
        runtime_env, {report.id for report in reports}, only,
        args.skill_expectations, args.show_skill_names,
    )
    if args.check_upstream:
        skill_findings.extend(check_skill_upstream(skills))
    broken_symlinks = scan_broken_symlinks(runtime_env, only=only)
    broken_symlinks = [(label, path) for label, path in broken_symlinks if path not in skill_links]
    broken_symlinks = _protect_labels(runtime_env, reports, broken_symlinks, set(args.public_server))
    hook_findings = audit_hooks(runtime_env, only=only)

    if args.no_instructions:
        instructions_ok, instructions_lines = None, []
    else:
        script_dir = Path(__file__).resolve().parent
        instructions_ok, instructions_lines = run_personal_instructions_check(
            script_dir, args.source, only
        )

    findings, baseline = evaluate_findings(
        reports=reports,
        broken_symlinks=broken_symlinks,
        hook_findings=hook_findings,
        instructions_ok=instructions_ok,
        instructions_lines=instructions_lines,
        canonical=args.canonical,
    )
    findings.extend(skill_findings)

    if args.as_json:
        print(
            render_json(
                runtime_env, reports, baseline, instructions_ok, instructions_lines, findings, skills
            ),
            end="",
        )
    else:
        print(
            render_human(
                runtime_env, reports, baseline, instructions_ok, instructions_lines, findings, skills
            ),
            end="",
        )

    has_errors = any(f.severity == "error" for f in findings)
    has_warnings = any(f.severity == "warning" for f in findings)
    if has_errors or (args.strict and has_warnings):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
