#!/usr/bin/env python3
"""Wire a personal instructions file into every detected AI agent's global context.

Source of truth: ~/cloud/config/ai/personal.md (stable on macOS and Ubuntu; override with
--source). For each installed provider the script uses the least invasive supported mechanism:

- config key: OpenCode ``instructions`` array,
- runtime hook that reads the file: Codex (SessionStart), Junie (UserPromptSubmit, once per
  session),
- symlink or @import: Claude Code rules, Gemini, Grok, Copilot.

Full runs also wire directory aliases, link this checkout's skills into ~/.agents/skills,
and link shared skills into Claude Code and Cursor.

Nothing is duplicated, and files managed by other tools (for example ~/.claude/CLAUDE.md or
~/.codex/AGENTS.md) are never modified. JSON/TOML edits are atomic and get a timestamped backup.
Re-running is safe: --check reports, --dry-run previews, --remove undoes.
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

DEFAULT_SOURCE = "~/cloud/config/ai/personal.md"
JUNIE_ID = "personal-instructions"
JUNIE_HELPER = Path("~/.junie/hooks/personal-instructions.sh").expanduser()
CODEX_START = "# personal-instructions:start"
CODEX_END = "# personal-instructions:end"
BACKUP_SUFFIX = ".before-personal-instructions-"


class SetupError(Exception):
    """A safe, user-actionable setup error."""


class Ctx:
    """Runtime context shared by all provider handlers."""

    def __init__(self, source_arg: str, dry: bool) -> None:
        self.source_arg = source_arg
        self.source_path = Path(source_arg).expanduser()
        self.dry = dry

    @property
    def shell_path(self) -> str:
        """Source path as a shell snippet ($HOME-prefixed when it lives under the home dir)."""
        home = str(Path.home())
        if self.source_arg == home or self.source_arg.startswith(home + os.sep):
            return "$HOME" + self.source_arg[len(home):]
        if self.source_arg.startswith("~/"):
            return "$HOME/" + self.source_arg[2:]
        return self.source_arg


# --- generic helpers -------------------------------------------------------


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
        raise SetupError("The config contains an unterminated string or block comment.")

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


def load_json(path: Path) -> tuple[dict[str, Any], str]:
    if not path.exists():
        return {}, ""
    original = path.read_text(encoding="utf-8-sig")
    if not original.strip():
        return {}, original
    try:
        config = json.loads(strip_jsonc(original))
    except (json.JSONDecodeError, SetupError) as error:
        raise SetupError(f"Cannot parse {path}: {error}") from error
    if not isinstance(config, dict):
        raise SetupError(f"The top-level value in {path} must be an object.")
    return config, original


def print_diff(path: Path, original: str, rendered: str) -> None:
    original = original if not original or original.endswith("\n") else original + "\n"
    diff = "".join(
        difflib.unified_diff(
            original.splitlines(keepends=True),
            rendered.splitlines(keepends=True),
            fromfile=str(path),
            tofile=f"{path} (updated)",
        )
    )
    if diff:
        print(diff, end="")


def write_text(path: Path, content: str, existed: bool) -> Optional[Path]:
    """Atomically write content; back up an existing file first."""
    path.parent.mkdir(parents=True, exist_ok=True)
    backup: Optional[Path] = None
    mode = 0o600
    if existed:
        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = path.with_name(f"{path.name}{BACKUP_SUFFIX}{timestamp}.bak")
        shutil.copy2(path, backup)
        mode = path.stat().st_mode & 0o777

    temporary_name: Optional[str] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False
        ) as temporary:
            temporary_name = temporary.name
            temporary.write(content)
        os.chmod(temporary_name, mode)
        os.replace(temporary_name, path)
    finally:
        if temporary_name is not None and os.path.exists(temporary_name):
            os.unlink(temporary_name)
    return backup


def save_json(path: Path, config: dict[str, Any], original: str, indent: int) -> str:
    """Persist a JSON config if it changed; returns a status message."""
    rendered = json.dumps(config, indent=indent, ensure_ascii=False) + "\n"
    if rendered == original:
        return "unchanged"
    if original:
        print_diff(path, original, rendered)
    if ctx.dry:
        return f"would update {path}"
    backup = write_text(path, rendered, existed=bool(original))
    message = f"updated {path}"
    if backup is not None:
        message += f" (backup: {backup.name})"
    return message


def ensure_symlink(link: Path, target: Path) -> tuple[bool, str]:
    if link.is_symlink():
        if link.resolve() == target.resolve():
            return True, f"ok ({link})"
        if ctx.dry:
            return True, f"would relink {link} -> {target}"
        link.unlink()
        link.symlink_to(target)
        return True, f"relinked {link} -> {target}"
    if link.exists():
        return False, f"skipped: {link} exists and is not a symlink (left untouched)"
    if ctx.dry:
        return True, f"would create symlink {link} -> {target}"
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(target)
    return True, f"created symlink {link} -> {target}"


def symlink_ok(link: Path, target: Path) -> bool:
    return link.is_symlink() and link.resolve() == target.resolve()


def has_binary(*names: str) -> bool:
    return any(shutil.which(name) is not None for name in names)


def wire_directory_aliases(home: Path, *, check: bool, dry: bool) -> tuple[bool, str, Optional[Path]]:
    """Make all three directory aliases resolve to one directory without replacing paths."""
    default_target = home / ".agents"
    aliases = (home / ".ai", home / ".agent", default_target)
    existing = [path for path in aliases if path.is_symlink() or path.exists()]
    for path in existing:
        if not path.is_dir():
            return False, f"{path} exists but does not resolve to a directory", None
    if existing and any(not existing[0].samefile(path) for path in existing[1:]):
        return False, "~/.ai, ~/.agent, and ~/.agents have conflicting directories", None

    target = next(
        (path for path in existing if not path.is_symlink()),
        existing[0] if existing else default_target,
    )
    missing = [path for path in aliases if path not in existing]
    if not missing:
        return True, "ok (~/.ai, ~/.agent, and ~/.agents resolve to the same directory)", target
    if check:
        return False, "missing " + ", ".join(f"~/{path.name}" for path in missing), target

    if not existing:
        missing.remove(target)
        if not dry:
            target.mkdir()

    for path in missing:
        if not dry:
            # Creating a link fails safely if the path appeared after inspection.
            path.symlink_to(target.name, target_is_directory=True)
    action = "would link" if dry else "linked"
    links = ", ".join(f"~/{path.name} -> ~/{target.name}" for path in missing)
    if dry and not existing:
        return True, f"would create ~/{target.name} and link {links}", target
    return True, f"{action} {links}", target


def skill_packages(source: Path) -> dict[str, Path]:
    if not source.is_dir():
        return {}
    return {
        skill.name: skill for skill in sorted(source.iterdir())
        if not skill.name.startswith(".") and (skill / "SKILL.md").is_file()
    }


def wire_skill_links(
    packages: dict[str, Path], destination: Path, display_root: str, *,
    check: bool, dry: bool, shared_source: Optional[Path] = None,
) -> list[tuple[bool, str]]:
    """Link direct skill packages without replacing conflicting entries."""
    if not packages:
        return []
    if (destination.is_symlink() or destination.exists()) and not destination.is_dir():
        return [(False, f"conflict: {display_root} exists but does not resolve to a directory")]

    results = []
    for name, package in sorted(packages.items()):
        link = destination / name
        display = f"{display_root}/{name}"
        target = shared_source / name if shared_source is not None else package
        try:
            if link.is_symlink() or link.exists():
                if link.is_dir() and link.samefile(package):
                    results.append((True, f"ok ({display})"))
                else:
                    results.append((False, f"conflict: {display} already exists; review against {target}"))
            elif check:
                results.append((False, f"missing {display}"))
            elif dry:
                results.append((True, f"would link {display} -> {target}"))
            else:
                destination.mkdir(parents=True, exist_ok=True)
                link.symlink_to(target, target_is_directory=True)
                results.append((True, f"linked {display} -> {target}"))
        except OSError as error:
            results.append((False, f"{display}: {error}"))
    return results


def wire_shared_skills(home: Path, agents_root: Optional[Path], *, check: bool, dry: bool) -> int:
    if agents_root is None:
        print("  repo-skill cannot link skills until ~/.agents resolves to a directory")
        return 1

    shared = agents_root / "skills"
    repo = Path(__file__).resolve().parents[1] / "skills"
    repo_packages = skill_packages(repo)
    vendor = repo / "vendor"
    duplicates = set()
    if vendor.is_dir():
        for publisher in sorted(vendor.iterdir()):
            if publisher.name.startswith("."):
                continue
            for name, package in skill_packages(publisher).items():
                if name in repo_packages:
                    duplicates.add(name)
                else:
                    repo_packages[name] = package
    for name in sorted(duplicates):
        print(f"  repo-skill conflict: multiple checkout packages named {name}")
        del repo_packages[name]
    if (shared.is_symlink() or shared.exists()) and not shared.is_dir():
        print("  repo-skill conflict: ~/.agents/skills exists but does not resolve to a directory")
        return 1
    results = wire_skill_links(repo_packages, shared, "~/.agents/skills", check=check, dry=dry)
    failures = len(duplicates)
    for ok, message in results:
        print(f"  repo-skill {message}")
        failures += not ok

    packages = skill_packages(shared)
    if check or dry:
        # Include repo packages that would be installed before wiring providers.
        for name, package in repo_packages.items():
            candidate = shared / name
            if not candidate.is_symlink() and not candidate.exists():
                packages[name] = package

    shared_source = home / ".agents" / "skills"
    for provider in (".claude", ".cursor"):
        results = wire_skill_links(
            packages, home / provider / "skills", f"~/{provider}/skills",
            check=check, dry=dry, shared_source=shared_source,
        )
        for ok, message in results:
            print(f"  shared-skill {message}")
            failures += not ok
    return failures


# --- Claude Code -----------------------------------------------------------


def detect_claude() -> bool:
    return has_binary("claude") or (Path.home() / ".claude").exists()


def check_claude() -> tuple[bool, str]:
    link = Path.home() / ".claude" / "rules" / "personal.md"
    if symlink_ok(link, ctx.source_path):
        return True, f"ok ({link})"
    return False, "not wired"


def apply_claude() -> tuple[bool, str]:
    return ensure_symlink(Path.home() / ".claude" / "rules" / "personal.md", ctx.source_path)


def remove_claude() -> tuple[bool, str]:
    link = Path.home() / ".claude" / "rules" / "personal.md"
    if symlink_ok(link, ctx.source_path):
        if ctx.dry:
            return True, f"would remove {link}"
        link.unlink()
        return True, f"removed {link}"
    return True, "nothing to remove"


# --- OpenCode --------------------------------------------------------------


def opencode_config_path() -> Path:
    config_home = Path(os.environ.get("XDG_CONFIG_HOME", "~/.config")).expanduser()
    config_dir = config_home / "opencode"
    jsonc_path = config_dir / "opencode.jsonc"
    json_path = config_dir / "opencode.json"
    if jsonc_path.exists() or not json_path.exists():
        return jsonc_path
    return json_path


def instructions_of(config: dict[str, Any]) -> Optional[list[Any]]:
    value = config.get("instructions")
    return value if isinstance(value, list) else None


def check_opencode() -> tuple[bool, str]:
    path = opencode_config_path()
    if not path.exists():
        return False, "config missing"
    config, _ = load_json(path)
    instructions = instructions_of(config)
    if instructions is not None and ctx.source_arg in instructions:
        return True, f"ok ({path}: instructions)"
    return False, "not wired"


def apply_opencode() -> tuple[bool, str]:
    path = opencode_config_path()
    config, original = load_json(path)
    instructions = config.get("instructions")
    if instructions is None:
        config["instructions"] = [ctx.source_arg]
    elif isinstance(instructions, list):
        if ctx.source_arg in instructions:
            return True, f"ok ({path}: instructions)"
        instructions.append(ctx.source_arg)
    else:
        raise SetupError(f"The existing 'instructions' setting in {path} must be an array.")
    message = save_json(path, config, original, indent=2)
    return True, message if message != "unchanged" else f"ok ({path}: instructions)"


def remove_opencode() -> tuple[bool, str]:
    path = opencode_config_path()
    if not path.exists():
        return True, "nothing to remove"
    config, original = load_json(path)
    instructions = config.get("instructions")
    if not isinstance(instructions, list) or ctx.source_arg not in instructions:
        return True, "nothing to remove"
    instructions[:] = [entry for entry in instructions if entry != ctx.source_arg]
    if not instructions:
        del config["instructions"]
    message = save_json(path, config, original, indent=2)
    return True, message if message != "unchanged" else "nothing to remove"


# --- Codex -----------------------------------------------------------------


def codex_block() -> str:
    return (
        f"{CODEX_START} (managed by scripts/wire-personal-instructions.py; re-run to restore)\n"
        "[[hooks.SessionStart]]\n"
        "\n"
        "[[hooks.SessionStart.hooks]]\n"
        'type = "command"\n'
        f"command = 'sh -c \"cat {ctx.shell_path}\"'\n"
        'statusMessage = "personal instructions"\n'
        "timeout = 5\n"
        f"{CODEX_END}\n"
    )


def codex_block_pattern() -> re.Pattern[str]:
    return re.compile(re.escape(CODEX_START) + r".*?" + re.escape(CODEX_END) + r"\n?", re.DOTALL)


def check_codex() -> tuple[bool, str]:
    path = Path.home() / ".codex" / "config.toml"
    if not path.exists():
        return False, "config.toml missing"
    text = path.read_text(encoding="utf-8")
    match = codex_block_pattern().search(text)
    if match is None:
        return False, "not wired"
    if f"cat {ctx.shell_path}" not in match.group(0):
        return False, "wired for a different --source (re-run apply)"
    return True, f"ok ({path}: SessionStart hook)"


def apply_codex() -> tuple[bool, str]:
    path = Path.home() / ".codex" / "config.toml"
    original = path.read_text(encoding="utf-8") if path.exists() else ""
    block = codex_block()
    pattern = codex_block_pattern()
    if pattern.search(original):
        rendered = pattern.sub(lambda _match: block, original, count=1)
        if rendered == original:
            return True, f"ok ({path}: SessionStart hook)"
    else:
        separator = "" if not original or original.endswith("\n") else "\n"
        rendered = original + separator + ("\n" if original.strip() else "") + block
    if ctx.dry:
        print_diff(path, original, rendered)
        return True, f"would append SessionStart hook to {path}"
    backup = write_text(path, rendered, existed=bool(original))
    message = f"appended SessionStart hook to {path}"
    if backup is not None:
        message += f" (backup: {backup.name})"
    return True, message


def remove_codex() -> tuple[bool, str]:
    path = Path.home() / ".codex" / "config.toml"
    if not path.exists():
        return True, "nothing to remove"
    original = path.read_text(encoding="utf-8")
    if CODEX_START not in original:
        return True, "nothing to remove"
    rendered = codex_block_pattern().sub("", original, count=1)
    if ctx.dry:
        print_diff(path, original, rendered)
        return True, f"would remove hook block from {path}"
    backup = write_text(path, rendered, existed=True)
    message = f"removed hook block from {path}"
    if backup is not None:
        message += f" (backup: {backup.name})"
    return True, message


# --- Junie -----------------------------------------------------------------


def junie_helper_script() -> str:
    return (
        "#!/bin/sh\n"
        "# Managed by scripts/wire-personal-instructions.py - re-run that script to restore.\n"
        "# Injects personal instructions into the first prompt of each Junie session.\n"
        f'src="{ctx.shell_path}"\n'
        '[ -r "$src" ] || exit 0\n'
        'sid=$(sed -n \'s/.*"session_id" *: *"\\([^"]*\\)".*/\\1/p\')\n'
        '[ -n "$sid" ] || sid=nosession\n'
        'sid=$(printf \'%s\' "$sid" | tr -c \'A-Za-z0-9._-\' \'_\')\n'
        'dir="$HOME/.local/share/personal-instructions/seen"\n'
        'mkdir -p "$dir" 2>/dev/null || exit 0\n'
        '[ -e "$dir/$sid" ] && exit 0\n'
        ': > "$dir/$sid" 2>/dev/null\n'
        'find "$dir" -type f -mtime +30 -delete 2>/dev/null\n'
        'cat "$src"\n'
    )


def junie_entry() -> dict[str, Any]:
    return {
        "id": JUNIE_ID,
        "hooks": [
            {
                "type": "command",
                "command": "$HOME/.junie/hooks/personal-instructions.sh",
                "timeout": 5,
            }
        ],
    }


def junie_entries(config: dict[str, Any]) -> Optional[list[Any]]:
    hooks = config.get("hooks")
    if not isinstance(hooks, dict):
        return None
    entries = hooks.get("UserPromptSubmit")
    return entries if isinstance(entries, list) else None


def junie_entry_present(config: dict[str, Any]) -> bool:
    entries = junie_entries(config)
    if entries is None:
        return False
    return any(
        isinstance(entry, dict) and entry.get("id") == JUNIE_ID for entry in entries
    )


def check_junie() -> tuple[bool, str]:
    path = Path.home() / ".junie" / "config.json"
    if not path.exists():
        return False, "config.json missing"
    config, _ = load_json(path)
    if not junie_entry_present(config):
        return False, "not wired"
    if not JUNIE_HELPER.exists():
        return False, f"missing helper {JUNIE_HELPER}"
    return True, f"ok ({path}: UserPromptSubmit hook)"


def apply_junie() -> tuple[bool, str]:
    helper_message = ""
    rendered_helper = junie_helper_script()
    if JUNIE_HELPER.exists() and JUNIE_HELPER.read_text(encoding="utf-8") == rendered_helper:
        helper_message = f"ok ({JUNIE_HELPER})"
    elif ctx.dry:
        helper_message = f"would write {JUNIE_HELPER}"
    else:
        backup = write_text(JUNIE_HELPER, rendered_helper, existed=JUNIE_HELPER.exists())
        os.chmod(JUNIE_HELPER, 0o755)
        helper_message = f"wrote {JUNIE_HELPER}"
        if backup is not None:
            helper_message += f" (backup: {backup.name})"

    path = Path.home() / ".junie" / "config.json"
    config, original = load_json(path)
    hooks = config.get("hooks")
    if hooks is None:
        config["hooks"] = {}
        hooks = config["hooks"]
    if not isinstance(hooks, dict):
        raise SetupError(f"The existing 'hooks' setting in {path} must be an object.")
    entries = hooks.get("UserPromptSubmit")
    if entries is None:
        hooks["UserPromptSubmit"] = []
        entries = hooks["UserPromptSubmit"]
    if not isinstance(entries, list):
        raise SetupError(f"hooks.UserPromptSubmit in {path} must be an array.")
    entries[:] = [
        entry
        for entry in entries
        if not (isinstance(entry, dict) and entry.get("id") == JUNIE_ID)
    ]
    entries.append(junie_entry())
    message = save_json(path, config, original, indent=4)
    if message == "unchanged":
        message = f"ok ({path}: UserPromptSubmit hook)"
    return True, f"{helper_message}; {message}"


def remove_junie() -> tuple[bool, str]:
    removed: list[str] = []
    if JUNIE_HELPER.exists():
        if not ctx.dry:
            JUNIE_HELPER.unlink()
        removed.append(str(JUNIE_HELPER))
    path = Path.home() / ".junie" / "config.json"
    if path.exists():
        config, original = load_json(path)
        entries = junie_entries(config)
        if entries is not None and junie_entry_present(config):
            entries[:] = [
                entry
                for entry in entries
                if not (isinstance(entry, dict) and entry.get("id") == JUNIE_ID)
            ]
            message = save_json(path, config, original, indent=4)
            removed.append(message if message != "unchanged" else str(path))
    if not removed:
        return True, "nothing to remove"
    return True, "removed " + ", ".join(removed)


# --- Gemini CLI ------------------------------------------------------------


def gemini_path() -> Path:
    return Path.home() / ".gemini" / "GEMINI.md"


def gemini_import_line() -> str:
    return f"@{ctx.source_path}"


def check_gemini() -> tuple[bool, str]:
    path = gemini_path()
    if symlink_ok(path, ctx.source_path):
        return True, f"ok ({path} symlink)"
    if path.exists() and not path.is_symlink():
        lines = path.read_text(encoding="utf-8").splitlines()
        if gemini_import_line() in (line.strip() for line in lines):
            return True, f"ok ({path}: @import)"
    return False, "not wired"


def apply_gemini() -> tuple[bool, str]:
    path = gemini_path()
    if path.exists() and not path.is_symlink():
        original = path.read_text(encoding="utf-8")
        if gemini_import_line() in (line.strip() for line in original.splitlines()):
            return True, f"ok ({path}: @import)"
        rendered = gemini_import_line() + "\n" + original
        if ctx.dry:
            print_diff(path, original, rendered)
            return True, f"would prepend @import to {path}"
        backup = write_text(path, rendered, existed=True)
        message = f"prepended @import to {path}"
        if backup is not None:
            message += f" (backup: {backup.name})"
        return True, message
    return ensure_symlink(path, ctx.source_path)


def remove_gemini() -> tuple[bool, str]:
    path = gemini_path()
    if symlink_ok(path, ctx.source_path):
        if not ctx.dry:
            path.unlink()
        return True, f"removed {path}"
    if path.exists() and not path.is_symlink():
        original = path.read_text(encoding="utf-8")
        lines = original.splitlines(keepends=True)
        kept = [line for line in lines if line.strip() != gemini_import_line()]
        if len(kept) != len(lines):
            rendered = "".join(kept)
            if ctx.dry:
                print_diff(path, original, rendered)
                return True, f"would remove @import from {path}"
            backup = write_text(path, rendered, existed=True)
            message = f"removed @import from {path}"
            if backup is not None:
                message += f" (backup: {backup.name})"
            return True, message
    return True, "nothing to remove"


# --- Grok / Cursor agent ---------------------------------------------------


def detect_grok() -> bool:
    return has_binary("grok", "cursor-agent") or (Path.home() / ".grok").exists()


def check_grok() -> tuple[bool, str]:
    link = Path.home() / ".grok" / "AGENTS.md"
    if symlink_ok(link, ctx.source_path):
        return True, f"ok ({link})"
    return False, "not wired"


def apply_grok() -> tuple[bool, str]:
    return ensure_symlink(Path.home() / ".grok" / "AGENTS.md", ctx.source_path)


def remove_grok() -> tuple[bool, str]:
    link = Path.home() / ".grok" / "AGENTS.md"
    if symlink_ok(link, ctx.source_path):
        if not ctx.dry:
            link.unlink()
        return True, f"removed {link}"
    return True, "nothing to remove"


# --- GitHub Copilot CLI ----------------------------------------------------


def detect_copilot() -> bool:
    return has_binary("copilot", "gh-copilot") or (Path.home() / ".copilot").exists()


def check_copilot() -> tuple[bool, str]:
    link = Path.home() / ".copilot" / "instructions" / "personal.md"
    if symlink_ok(link, ctx.source_path):
        return True, f"ok ({link})"
    return False, "not wired"


def apply_copilot() -> tuple[bool, str]:
    return ensure_symlink(Path.home() / ".copilot" / "instructions" / "personal.md", ctx.source_path)


def remove_copilot() -> tuple[bool, str]:
    link = Path.home() / ".copilot" / "instructions" / "personal.md"
    if symlink_ok(link, ctx.source_path):
        if not ctx.dry:
            link.unlink()
        return True, f"removed {link}"
    return True, "nothing to remove"


# --- registry --------------------------------------------------------------

PROVIDERS: list[tuple[str, Callable[[], bool], Callable[[], tuple[bool, str]], Callable[[], tuple[bool, str]], Callable[[], tuple[bool, str]]]] = [
    ("claude", detect_claude, check_claude, apply_claude, remove_claude),
    ("opencode", lambda: has_binary("opencode") or opencode_config_path().parent.exists(), check_opencode, apply_opencode, remove_opencode),
    ("codex", lambda: has_binary("codex") or (Path.home() / ".codex").exists(), check_codex, apply_codex, remove_codex),
    ("junie", lambda: has_binary("junie") or (Path.home() / ".junie").exists(), check_junie, apply_junie, remove_junie),
    ("gemini", lambda: has_binary("gemini") or (Path.home() / ".gemini").exists(), check_gemini, apply_gemini, remove_gemini),
    ("grok", detect_grok, check_grok, apply_grok, remove_grok),
    ("copilot", detect_copilot, check_copilot, apply_copilot, remove_copilot),
]


# --- clipboard / manual tools ----------------------------------------------


def copy_source() -> int:
    text = ctx.source_path.read_text(encoding="utf-8")
    for command in (
        ["pbcopy"],
        ["wl-copy"],
        ["xclip", "-selection", "clipboard"],
        ["xsel", "--clipboard", "--input"],
    ):
        if shutil.which(command[0]) is None:
            continue
        try:
            subprocess.run(command, input=text.encode("utf-8"), check=True)
        except (OSError, subprocess.SubprocessError) as error:
            print(f"error: {' '.join(command)} failed: {error}", file=sys.stderr)
            return 1
        print(f"Copied {ctx.source_arg} to the clipboard via {command[0]}.")
        return 0
    print("error: no clipboard command found (tried pbcopy, wl-copy, xclip, xsel)", file=sys.stderr)
    return 1


def print_manual_notes() -> None:
    print()
    print("No file mechanism (paste manually; use --copy to put the file on the clipboard):")
    print("  Cursor IDE, JetBrains AI Assistant, Claude/ChatGPT/Gemini desktop apps, web Copilot")
    print("Not modified (unknown consumer): ~/.ai/AGENTS.md")
    print("One-time step for Codex: run `codex`, open /hooks, review and trust the")
    print('  "personal instructions" SessionStart hook (Codex skips untrusted hooks).')


# --- main ------------------------------------------------------------------


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", default=DEFAULT_SOURCE, help="instructions file to wire in")
    parser.add_argument("--dry-run", action="store_true", help="show planned changes without writing")
    parser.add_argument("--check", action="store_true", help="report wiring status; exit 1 if unwired")
    parser.add_argument("--remove", action="store_true", help="undo wiring done by this script")
    parser.add_argument("--copy", action="store_true", help="copy the source file to the clipboard")
    parser.add_argument("--only", default=None, help="comma-separated provider subset to act on")
    return parser.parse_args()


def main() -> int:
    global ctx
    args = parse_args()
    ctx = Ctx(args.source, dry=args.dry_run)

    if args.copy:
        if not ctx.source_path.exists():
            print(f"error: source not found: {ctx.source_path}", file=sys.stderr)
            return 1
        return copy_source()

    if not ctx.source_path.exists() and not args.remove:
        print(f"error: source not found: {ctx.source_path}", file=sys.stderr)
        return 1

    only: Optional[set[str]] = None
    if args.only:
        only = {name.strip() for name in args.only.split(",") if name.strip()}
        known = {name for name, *_ in PROVIDERS}
        unknown = only - known
        if unknown:
            print(f"error: unknown provider(s): {', '.join(sorted(unknown))}", file=sys.stderr)
            return 1

    mode = "check" if args.check else ("remove" if args.remove else "apply")
    label = mode + (" (dry-run)" if args.dry_run and mode != "check" else "")
    print(f"source: {ctx.source_path} ({label})")
    print()

    failures = 0
    if only is None and mode != "remove":
        home = Path.home()
        planned_root = None
        try:
            ok, message, planned_root = wire_directory_aliases(
                home, check=mode == "check", dry=ctx.dry,
            )
        except OSError as error:
            ok, message = False, str(error)
        if not ok:
            failures += 1
        print(f"  directory-aliases {message}")

        agents_root = home / ".agents"
        skill_root = agents_root if agents_root.is_dir() else planned_root
        try:
            failures += wire_shared_skills(home, skill_root, check=mode == "check", dry=ctx.dry)
        except OSError as error:
            failures += 1
            print(f"  shared-skill {error}")

    wired = 0
    detected = 0
    for name, detect, check, apply_fn, remove_fn in PROVIDERS:
        if only is not None and name not in only:
            continue
        if not detect():
            continue
        detected += 1
        try:
            if mode == "check":
                ok, message = check()
            elif mode == "remove":
                ok, message = remove_fn()
            else:
                ok, message = apply_fn()
                if mode == "apply" and ok and not ctx.dry:
                    recheck, _ = check()
                    if not recheck:
                        ok = False
                        message = f"post-apply check failed: {message}"
        except (OSError, SetupError) as error:
            ok, message = False, str(error)
        if ok:
            wired += 1
        else:
            failures += 1
        print(f"  {name:<9} {message}")

    print()
    if mode == "check":
        print(f"{wired}/{detected} detected providers wired")
        if failures:
            print("run scripts/wire-personal-instructions.py to fix")
    elif mode == "remove":
        print("wiring removed; re-run the script to restore it")
    else:
        print(f"{wired}/{detected} detected providers wired" + (" (dry-run)" if args.dry_run else ""))
        print_manual_notes()
    return 1 if failures else 0


ctx: Ctx = Ctx(DEFAULT_SOURCE, dry=False)

if __name__ == "__main__":
    raise SystemExit(main())
