"""A new machine of the public Core: `runner/home.py` gives its home the guide, the principles, the role skills and a
Wiki of the user's own. Run from a copy laid out like the export (no personal.py, no owner's runtime)."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import wiki

SWARM = Path(__file__).resolve().parents[1]


class NewHomeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        core = self.tmp / "core"
        shutil.copytree(SWARM / "runner", core / "runner",
                        ignore=shutil.ignore_patterns("personal.py", "test_*", "recall*", "__pycache__"))
        shutil.copytree(SWARM / "home", core / "home")
        shutil.copytree(SWARM / "skills", core / "skills")
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.cmd = [sys.executable, str(core / "runner/home.py"), "--id", "ada", "--name", "Ada", "--pronoun", "she",
                    "--lang", "en"]
        self.env = {"PATH": os.environ["PATH"], "HOME": str(self.home), "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_CONFIG_GLOBAL": os.devnull}

    def run_home(self):
        return subprocess.run(self.cmd, env=self.env, capture_output=True, text=True, timeout=60, check=True).stdout

    def test_config_dir_leaves_default_claude_home_alone(self):
        from unittest import mock
        import home
        with mock.patch.object(home.accounts, "accounts_for", return_value=[object()]), \
                mock.patch.object(home.accounts, "to_legacy_claude", return_value={"config_dir":"private"}):
            home.install(self.home, home.person_of(), wiki_on=False)
        self.assertFalse((self.home / ".claude").exists())
        self.assertTrue((self.home / ".codex/skills/worker/SKILL.md").is_file())

    def test_research_coordinator_can_verify_work_across_engines(self):
        self.run_home()
        for folder in (".claude/skills", ".codex/skills", ".gemini/config/skills"):
            root = self.home / folder
            lead = (root / "orchestrate/SKILL.md").read_text()
            guide = (root / "agentix/SKILL.md").read_text()
            self.assertIn("direction Ada chose", lead)
            self.assertIn("inspect the smallest useful evidence yourself", lead)
            monitor = (root / "monitor/SKILL.md").read_text()
            self.assertIn("Preserve decision references and open commitments", lead)
            self.assertNotIn("reload this skill", lead)
            self.assertIn("Leave Monitor channels unsubscribed", lead)
            self.assertIn("Send reproducible defects to the Worker", monitor)
            self.assertIn("retries, recovery and routine tests within approved limits", monitor)
            self.assertIn("Alert the Coordinator, with the run ID and links, to milestones", monitor)
            self.assertIn("anything that may affect the validity of results", monitor)
            self.assertIn("A reported outage stays yours", monitor)
            self.assertIn("keep an owner and a next check", monitor)
            self.assertNotIn("or waits on Ada after asking", monitor)
            self.assertIn("Your authority ends at research quality", lead)
            self.assertIn("plan, implementation, data, conclusions or paper", lead)
            self.assertIn("Discussion’s included", lead)
            self.assertIn("Bring unresolved research disagreements to Ada with evidence", lead)
            self.assertIn("Operations belong to Monitor", lead)
            self.assertIn("A passing test can still exercise a different method", lead)
            self.assertNotIn("Load the assigned role skill", guide)
            self.assertNotIn("board-only orchestrator", lead)
            self.assertNotIn("for coordination only", guide)

    def test_a_new_home_knows_the_board_its_roles_and_the_memory(self):
        self.assertEqual(self.run_home(), "")
        home = self.home
        guide = (home / "AGENTS.md").read_text()
        self.assertIn("You are an agent on Ada's Agentix board", guide)
        self.assertIn('<cited from="ada">', guide)
        self.assertIn("in English", guide)
        self.assertEqual((home / ".gemini/config/rules/agentix.md").resolve(), (home / "AGENTS.md").resolve())
        # Claude Code and Codex get the guide and the principles through the ACP systemPrompt of Agentix sessions only,
        # so ~/.codex/AGENTS.md stays the user's own file and ~/.claude/rules gets nothing.
        self.assertFalse((home / ".codex/AGENTS.md").exists())
        self.assertFalse((home / ".claude/rules").exists() and any((home / ".claude/rules").iterdir()))
        self.assertEqual([b["text"].split("\n", 1)[0] for b in wiki.guide_blocks(home)],
                         ["# Agentix", "# Working principles", "# Memory"])
        # Every role skill, rendered for Ada, where each engine looks for skills.
        skills = sorted(p.name for p in (SWARM / "skills").iterdir() if (p / "SKILL.md").is_file())
        self.assertIn("memory-maintainer", skills)
        self.assertIn("everything", skills)
        for folder in (".claude/skills", ".codex/skills", ".gemini/config/skills"):
            self.assertEqual(sorted(p.name for p in (home / folder).iterdir()), skills)
            assistant = (home / folder / "everything/SKILL.md").read_text()
            self.assertIn('pin="none"', assistant)
            self.assertIn("when Ada needs", assistant)
        maintainer = (home / ".claude/skills/memory-maintainer/SKILL.md").read_text()
        self.assertIn('subscribe(channel="*", from="ada")', maintainer)
        self.assertIn("Every message she sends", maintainer)
        self.assertIn("For Harness requests", maintainer)
        self.assertIn("Memory reviews and Dream write only to the Wiki", maintainer)
        self.assertIn("Only start daily Dream when explicitly assigned", maintainer)
        self.assertNotIn("You write only the Wiki", maintainer)
        for skill in skills:
            self.assertNotIn("{{", (home / ".codex/skills" / skill / "SKILL.md").read_text())
        # A Wiki of her own, with the memory rules mounted for every engine.
        root = home / "personal-wiki"
        log = subprocess.check_output(["git", "log", "--format=%s"], cwd=root, text=True, env=self.env)
        self.assertEqual(log.strip(), "New Wiki")
        self.assertIn("How Ada wants agents to work", (root / "preferences.md").read_text())
        rules = (home / "MEMORY-RULES.md").read_text()
        self.assertIn("her life or work", rules)
        self.assertNotIn("{{", rules + guide + (home / "PRINCIPLES.md").read_text())
        self.assertEqual((home / ".codex/rules/memory-rules.md").resolve(), (home / "MEMORY-RULES.md").resolve())
        self.assertEqual((home / ".codex/rules/wiki-0-profile.md").resolve(), (root / "profile.md").resolve())

    def test_running_again_keeps_what_the_user_made(self):
        (self.home / ".gemini/config/rules").mkdir(parents=True)
        (self.home / ".gemini/config/rules/agentix.md").write_text("my own agy rule\n")
        self.assertIn("left %s as it is" % (self.home / ".gemini/config/rules/agentix.md"), self.run_home())
        (self.home / "AGENTS.md").write_text("edited guide\n")
        (self.home / "personal-wiki/profile.md").write_text("mine\n")
        self.run_home()
        self.assertEqual((self.home / "AGENTS.md").read_text(), "edited guide\n")
        self.assertEqual((self.home / ".gemini/config/rules/agentix.md").read_text(), "my own agy rule\n")
        self.assertEqual((self.home / "personal-wiki/profile.md").read_text(), "mine\n")


    def test_ablations_leave_out_the_wiki_and_the_skills(self):
        self.run_home()
        self.assertTrue((self.home / ".claude/skills/worker").is_symlink())
        subprocess.run(self.cmd + ["--ablate", "noskills"], env=self.env, check=True, timeout=60)
        for folder in (".claude/skills", ".codex/skills", ".gemini/config/skills"):
            self.assertEqual(sorted(p.name for p in (self.home / folder).iterdir()), ["agentix", "memory-maintainer"])
        subprocess.run(self.cmd + ["--ablate", "nowiki,noskills"], env=self.env, check=True, timeout=60)
        for folder in (".claude/skills", ".codex/skills", ".gemini/config/skills"):
            self.assertEqual(sorted(p.name for p in (self.home / folder).iterdir()), ["agentix"])
        fresh = self.tmp / "fresh"
        fresh.mkdir()
        subprocess.run(self.cmd + ["--ablate", "nowiki"], env={**self.env, "HOME": str(fresh)}, check=True, timeout=60)
        self.assertFalse((fresh / "personal-wiki").exists())
        self.assertFalse((fresh / "MEMORY-RULES.md").exists())
        self.assertTrue((fresh / ".claude/skills/worker/SKILL.md").is_file())
        self.assertFalse((fresh / ".claude/skills/memory-maintainer").exists())
        guide = (fresh / "AGENTS.md").read_text()
        self.assertIn("PRINCIPLES.md", guide)
        self.assertNotRegex(guide, "MEMORY-RULES|personal-wiki|memory-maintainer")


if __name__ == "__main__":
    unittest.main()
