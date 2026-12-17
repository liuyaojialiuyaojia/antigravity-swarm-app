"""The board's skill library (library.py): what each engine's skill folder gets."""

import os
import tempfile
import unittest
from pathlib import Path

import library


def skill(folder, name):
    (folder / name).mkdir(parents=True)
    (folder / name / "SKILL.md").write_text("---\nname: %s\ndescription: x\n---\n" % name)


class LibraryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(os.path.realpath(self.tmp.name))
        self.lib = self.home / "skills"
        self.roles = self.home / ".local/share/agentix/skills"

    def tearDown(self):
        self.tmp.cleanup()

    def test_names_are_folders_with_a_skill_file(self):
        skill(self.lib, "paper-writing")
        skill(self.lib, "remote-compute")
        (self.lib / "notes").mkdir()
        (self.lib / ".hidden").mkdir()
        (self.lib / ".hidden" / "SKILL.md").write_text("x")
        self.assertEqual(library.names(self.home), ["paper-writing", "remote-compute"])
        self.assertEqual(library.names(self.home / "nowhere"), [])

    def test_links_into_every_folder_and_leaves_the_engines_own(self):
        skill(self.lib, "paper-writing")
        skill(self.roles, "worker")
        codex = self.home / ".codex/skills"
        skill(codex, "imagegen")  # the engine's own skill
        (codex / "worker").parent.mkdir(parents=True, exist_ok=True)
        (codex / "worker").symlink_to(self.roles / "worker")
        notes = library.link(self.home, [".codex/skills", ".gemini/config/skills"])
        self.assertEqual(notes, [])
        for folder in (codex, self.home / ".gemini/config/skills"):
            self.assertEqual((folder / "paper-writing").readlink(), self.lib / "paper-writing")
        self.assertTrue((codex / "imagegen" / "SKILL.md").is_file())
        self.assertEqual((codex / "worker").readlink(), self.roles / "worker")
        self.assertTrue(library.is_ours(self.home, codex / "worker"))
        self.assertFalse(library.is_ours(self.home, codex / "imagegen"))

    def test_something_else_by_the_same_name_stays(self):
        skill(self.lib, "paper-writing")
        claude = self.home / ".claude/skills"
        skill(claude, "paper-writing")  # a real copy (before the move into the library)
        (claude / "gpt-handoff").symlink_to(self.home / "elsewhere" / "gpt-handoff")
        skill(self.lib, "gpt-handoff")
        notes = library.link(self.home, [".claude/skills"])
        self.assertEqual(len(notes), 2)
        self.assertFalse((claude / "paper-writing").is_symlink())
        self.assertEqual((claude / "gpt-handoff").readlink(), self.home / "elsewhere" / "gpt-handoff")

    def test_a_skill_that_left_the_library_loses_its_links(self):
        skill(self.lib, "paper-writing")
        skill(self.lib, "research-idea")
        library.link(self.home, [".codex/skills"])
        (self.lib / "research-idea" / "SKILL.md").unlink()
        (self.lib / "research-idea").rmdir()
        library.link(self.home, [".codex/skills"])
        self.assertEqual(sorted(os.listdir(self.home / ".codex/skills")), ["paper-writing"])


if __name__ == "__main__":
    unittest.main()
