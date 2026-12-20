"""Exercise the same Wiki refresh loop as the runner, against a disposable origin."""
import os
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import wiki


class WikiSyncTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.remote = self.home / "origin"
        self.root = self.home / "personal-wiki"
        patch = mock.patch.dict(os.environ, {"HOME": tmp.name, "GIT_CONFIG_NOSYSTEM": "1",
                                "GIT_AUTHOR_NAME": "Test", "GIT_COMMITTER_NAME": "Test",
                                "GIT_AUTHOR_EMAIL": "test@example.org", "GIT_COMMITTER_EMAIL": "test@example.org"})
        patch.start()
        self.addCleanup(patch.stop)
        self.git(self.home, "init", "-qb", "main", "origin")
        self.save(self.remote, "original")
        self.git(self.home, "clone", "-q", "origin", "personal-wiki")
        self.save(self.remote, "new")
        self.assertEqual(wiki.sync_once(self.root), "disabled")
        self.assertEqual((self.root / "note.md").read_text(), "original")
        self.git(self.root, "config", "--local", "agentix.wikiSync", "true")

    def git(self, path, *args):
        return subprocess.check_output(["git", *args], cwd=path, timeout=8)

    def save(self, path, text):
        (path / "note.md").write_text(text)
        self.git(path, "add", "note.md")
        self.git(path, "commit", "-qm", text)

    def test_runner_loop_and_status(self):
        with mock.patch.object(wiki, "SYNC_STATE", "disabled"):
            done = threading.Event()
            def observe(*args):
                if args[-1] == "current":
                    self.git(self.root, "config", "agentix.wikiSync", "false")
                    done.set()
            thread = wiki.start_sync(self.home, observe, interval=0.05)
            thread.join(8)
            self.assertFalse(thread.is_alive())
            self.assertTrue(done.is_set())
            self.assertEqual((self.root / "note.md").read_text(), "new")
            self.assertEqual(wiki.api(self.root, "status")["sync"], "disabled")

    def test_dirty_and_staged_untouched(self):
        note = self.root / "note.md"
        note.write_text("local")
        self.git(self.root, "add", "note.md")
        note.write_text("more")
        self.assertEqual(wiki.sync_once(self.root), "local edits")
        self.assertEqual(note.read_text(), "more")
        self.assertEqual(self.git(self.root, "show", ":note.md"), b"local")

    def test_untracked_untouched(self):
        (self.root / "new.md").write_text("draft")
        self.assertEqual(wiki.sync_once(self.root), "local edits")

    def test_diverged_and_ahead(self):
        self.save(self.root, "unpublished")
        self.assertEqual(wiki.sync_once(self.root), "local commits or divergence")
        self.assertEqual((self.remote / "note.md").read_text(), "new")
        self.assertEqual((self.root / "note.md").read_text(), "unpublished")
        self.assertFalse((self.root / ".git/MERGE_HEAD").exists())

    def test_other_branch(self):
        self.git(self.root, "checkout", "-qb", "testing")
        self.assertEqual(wiki.sync_once(self.root), "unexpected branch")

    def test_network_failure(self):
        self.remote.rename(self.home / "offline")
        self.assertEqual(wiki.sync_once(self.root), "sync failed")
        self.assertEqual((self.root / "note.md").read_text(), "original")

    def test_current_and_ahead(self):
        self.assertEqual(wiki.sync_once(self.root), "current")
        self.assertEqual(wiki.sync_once(self.root), "current")
        self.save(self.root, "ahead")
        self.assertEqual(wiki.sync_once(self.root), "local commits or divergence")
        self.assertEqual((self.remote / "note.md").read_text(), "new")
