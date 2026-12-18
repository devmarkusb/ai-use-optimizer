"""Verify that vendored skill directories match their upstream Git tree IDs."""

import hashlib
import json
import os
import stat
import unittest
from pathlib import Path


VENDOR = Path(__file__).resolve().parents[1] / "skills/vendor/mattpocock"


def git_object_id(kind: str, data: bytes) -> bytes:
    header = f"{kind} {len(data)}\0".encode("ascii")
    return hashlib.sha1(header + data).digest()


def git_tree_id(directory: Path) -> bytes:
    entries = []
    for path in directory.iterdir():
        name = os.fsencode(path.name)
        mode = path.lstat().st_mode
        if stat.S_ISDIR(mode):
            entries.append((name + b"/", b"40000 " + name + b"\0" + git_tree_id(path)))
            continue
        if stat.S_ISLNK(mode):
            git_mode = b"120000"
            data = os.fsencode(os.readlink(path))
        elif stat.S_ISREG(mode):
            git_mode = b"100755" if mode & stat.S_IXUSR else b"100644"
            data = path.read_bytes()
        else:
            raise ValueError(f"Unsupported file type in vendored skill: {path}")
        entries.append((name, git_mode + b" " + name + b"\0" + git_object_id("blob", data)))
    # Git sorts directories as though their names end in a slash.
    return git_object_id("tree", b"".join(entry for _, entry in sorted(entries)))


class VendoredSkillTests(unittest.TestCase):
    def test_vendored_skills_match_pinned_trees(self):
        trees = json.loads((VENDOR / "source.json").read_text(encoding="utf-8"))["trees"]
        names = {Path(path).name for path in trees}
        self.assertTrue(names, "No vendored skill trees are pinned")
        self.assertEqual(len(names), len(trees), "Pinned skill names must be unique")
        self.assertEqual(names, {path.name for path in VENDOR.iterdir() if path.is_dir()})
        for path, expected in trees.items():
            name = Path(path).name
            with self.subTest(skill=name):
                directory = VENDOR / name
                self.assertFalse(directory.is_symlink(), f"{name} must be a vendored directory")
                self.assertEqual(git_tree_id(directory).hex(), expected, f"{name} differs from its pin")
