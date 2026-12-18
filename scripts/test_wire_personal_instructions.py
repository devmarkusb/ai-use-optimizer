"""Exercise directory alias and skill wiring against disposable home directories."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).with_name("wire-personal-instructions.py")


class TestDirectoryAliases(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.source = self.home / "personal.md"
        self.source.touch()
        self.ai = self.home / ".ai"
        self.agent = self.home / ".agent"
        self.shared = self.home / ".agents"
        self.repo = self.home / "checkout"
        self.script = self.repo / "scripts" / SCRIPT.name
        self.script.parent.mkdir(parents=True)
        shutil.copyfile(SCRIPT, self.script)

    def wire(self, *args):
        env = dict(os.environ, HOME=str(self.home), XDG_CONFIG_HOME=str(self.home / ".config"), PATH="")
        return subprocess.run(
            [sys.executable, str(self.script), "--source", str(self.source), *args],
            env=env, text=True, capture_output=True,
        )

    def test_existing_directory_becomes_target_for_missing_alias(self):
        aliases = (self.ai, self.agent, self.shared)
        for existing in aliases:
            with self.subTest(existing=existing.name):
                missing = [path for path in aliases if path != existing]
                existing.mkdir()
                self.assertEqual(self.wire("--check").returncode, 1)
                self.assertEqual(self.wire("--dry-run").returncode, 0)
                self.assertTrue(all(not path.is_symlink() for path in missing))
                self.assertEqual(self.wire().returncode, 0)
                for path in missing:
                    self.assertEqual(path.readlink(), Path(existing.name))
                self.assertEqual(self.wire("--check").returncode, 0)
                self.assertEqual(self.wire().returncode, 0)
                for path in missing:
                    path.unlink()
                existing.rmdir()

    def test_fresh_home_uses_agents_directory(self):
        self.assertIn("would create ~/.agents", self.wire("--dry-run").stdout)
        self.assertFalse(self.shared.exists())
        self.assertEqual(self.wire().returncode, 0)
        self.assertTrue(self.shared.is_dir())
        self.assertFalse(self.shared.is_symlink())
        self.assertEqual(self.ai.readlink(), Path(".agents"))
        self.assertEqual(self.agent.readlink(), Path(".agents"))
        self.assertEqual(self.wire("--remove").returncode, 0)
        self.assertTrue(self.ai.samefile(self.agent))
        self.assertTrue(self.ai.samefile(self.shared))

    def test_existing_symlink_and_real_directory_share_target(self):
        self.shared.mkdir()
        self.ai.symlink_to(".agents")
        self.assertEqual(self.wire().returncode, 0)
        self.assertEqual(self.agent.readlink(), Path(".agents"))
        self.assertEqual(self.wire("--check").returncode, 0)

    def test_existing_conflicts_are_preserved(self):
        self.ai.mkdir()
        self.shared.mkdir()
        self.assertEqual(self.wire().returncode, 1)
        self.assertFalse(self.ai.is_symlink())
        self.assertFalse(self.shared.is_symlink())
        self.assertFalse(self.agent.exists())
        self.shared.rmdir()
        self.agent.symlink_to("missing")
        self.assertEqual(self.wire().returncode, 1)
        self.assertEqual(self.agent.readlink(), Path("missing"))
        self.assertFalse(self.shared.is_symlink())

    def test_provider_only_runs_leave_aliases_unconfigured(self):
        self.ai.mkdir()
        self.make_skill("review")
        self.assertEqual(self.wire("--only", "codex").returncode, 0)
        self.assertFalse(self.agent.is_symlink())
        self.assertFalse((self.ai / "skills").exists())

    def make_skill(self, name):
        skill = self.repo / "skills" / name
        skill.mkdir(parents=True)
        (skill / "SKILL.md").touch()
        return skill

    def test_vendor_conflicts_skip_only_ambiguous_names(self):
        self.make_skill("review")
        self.make_skill("vendor/example/review")
        study = self.make_skill("vendor/example/study")
        result = self.wire()
        self.assertEqual(result.returncode, 1)
        self.assertIn("multiple checkout packages named review", result.stdout)
        for root in (self.shared, self.home / ".claude", self.home / ".cursor"):
            self.assertFalse((root / "skills/review").is_symlink())
            self.assertEqual((root / "skills/study").resolve(), study.resolve())

    def test_links_checkout_skills_and_reports_missing_without_writing(self):
        review = self.make_skill("review")
        study = self.make_skill("vendor/example/study")
        (self.repo / "skills" / "notes").mkdir()
        skills = self.shared / "skills"
        check = self.wire("--check")
        self.assertEqual(check.returncode, 1)
        self.assertIn("missing ~/.agents/skills/review", check.stdout)
        dry = self.wire("--dry-run")
        self.assertEqual(dry.returncode, 0)
        self.assertIn("would link ~/.agents/skills/review", dry.stdout)
        self.assertIn("would link ~/.claude/skills/review", dry.stdout)
        self.assertIn("would link ~/.cursor/skills/review", dry.stdout)
        self.assertFalse(self.shared.exists())
        self.assertFalse((self.home / ".claude").exists())
        self.assertFalse((self.home / ".cursor").exists())

        self.assertEqual(self.wire().returncode, 0)
        for skill in (review, study):
            link = skills / skill.name
            self.assertTrue(link.is_symlink())
            self.assertEqual(link.resolve(), skill.resolve())
            for provider in (".claude", ".cursor"):
                provider_link = self.home / provider / "skills" / skill.name
                self.assertEqual(provider_link.readlink(), link)
                self.assertEqual(provider_link.resolve(), skill.resolve())
        self.assertFalse((skills / "notes").exists())
        self.assertEqual(self.wire("--check").returncode, 0)
        self.assertEqual(self.wire().returncode, 0)

    def test_reports_conflicts_under_existing_alias_target_and_links_other_skills(self):
        for name in ("review", "study", "more"):
            self.make_skill(name)
        skills = self.ai / "skills"
        skills.mkdir(parents=True)
        (skills / "review").mkdir()
        (skills / "review" / "SKILL.md").write_text("existing package")
        (skills / "study").symlink_to("missing-target")
        for args in (("--dry-run",), ()):
            with self.subTest(args=args):
                result = self.wire(*args)
                self.assertEqual(result.returncode, 1)
                self.assertIn("conflict: ~/.agents/skills/review", result.stdout)
                self.assertIn("conflict: ~/.agents/skills/study", result.stdout)
                self.assertEqual((skills / "review" / "SKILL.md").read_text(), "existing package")
                self.assertEqual((skills / "study").readlink(), Path("missing-target"))
                self.assertEqual((skills / "more").is_symlink(), not args)

    def test_links_shared_skills_and_preserves_provider_conflicts(self):
        source = self.shared / "skills"
        for name in ("review", "study", "more"):
            (source / name).mkdir(parents=True)
            (source / name / "SKILL.md").touch()
        (source / "notes").mkdir()

        claude = self.home / ".claude" / "skills"
        claude.mkdir(parents=True)
        (claude / "review").write_text("keep this file")
        cursor = self.home / ".cursor" / "skills"
        cursor.mkdir(parents=True)
        (cursor / "study").symlink_to("missing-target")
        (cursor / "more").symlink_to(source / "more")

        dry = self.wire("--dry-run")
        self.assertEqual(dry.returncode, 1)
        self.assertIn("would link ~/.claude/skills/study", dry.stdout)
        self.assertFalse((claude / "study").is_symlink())
        result = self.wire()
        self.assertEqual(result.returncode, 1)
        self.assertIn("conflict: ~/.claude/skills/review", result.stdout)
        self.assertIn("conflict: ~/.cursor/skills/study", result.stdout)
        self.assertIn("ok (~/.cursor/skills/more)", result.stdout)
        self.assertEqual((claude / "review").read_text(), "keep this file")
        self.assertEqual((cursor / "study").readlink(), Path("missing-target"))
        self.assertEqual((claude / "study").readlink(), source / "study")
        self.assertEqual((cursor / "review").readlink(), source / "review")
        self.assertFalse((cursor / "notes").exists())
