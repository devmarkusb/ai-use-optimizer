# Matt Pocock's skills

These four packages are unmodified copies from
[mattpocock/skills at 61703f8](https://github.com/mattpocock/skills/tree/61703f8f71d668e40369940cc95e0d758d02e67b)
under the [MIT license](LICENSE).

- `skills/engineering/codebase-design`
- `skills/engineering/diagnosing-bugs`
- `skills/engineering/retro` (invoke explicitly)
- `skills/productivity/writing-for-agents` (used by `retro`)

[source.json](source.json) records the revision and Git tree ID of each upstream directory.
To refresh, review the upstream diff, replace the complete package directories and license from
one commit, then update the revision here and in the manifest. Use `git rev-parse <commit>:<path>`
in the upstream checkout for each tree ID. Run `python3 -m unittest discover -s scripts` from the
repository root to verify the local package trees against the pins offline. The provider audit's
`--check-upstream` compares the pins with the upstream default branch.
