import os
import subprocess
import tempfile
import threading
import unittest

import gitsync


def sh(cwd, *args):
    subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True)


class CheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = self.tmp.name
        self.origin = os.path.join(root, "origin.git")
        sh(root, "git", "init", "-q", "--bare", "-b", "main", self.origin)
        self.repo = os.path.join(root, "repo")
        sh(root, "git", "init", "-q", "-b", "main", self.repo)
        sh(self.repo, "git", "config", "user.email", "t@example.com")
        sh(self.repo, "git", "config", "user.name", "t")
        with open(os.path.join(self.repo, "a.txt"), "w") as f:
            f.write("one\n")
        sh(self.repo, "git", "add", "a.txt")
        sh(self.repo, "git", "commit", "-q", "-m", "one")
        sh(self.repo, "git", "remote", "add", "origin", self.origin)
        sh(self.repo, "git", "push", "-q", "-u", "origin", "main")

    def tearDown(self):
        self.tmp.cleanup()

    def test_clean_repo_is_none(self):
        self.assertIsNone(gitsync.check(self.repo))

    def test_not_a_repo_and_missing_folder(self):
        self.assertIsNone(gitsync.check(self.tmp.name))
        self.assertIsNone(gitsync.check(os.path.join(self.tmp.name, "nope")))
        self.assertIsNone(gitsync.check(None))

    def test_modified_tracked_file_counts(self):
        with open(os.path.join(self.repo, "a.txt"), "a") as f:
            f.write("two\n")
        self.assertEqual(gitsync.check(self.repo), {"dirty": 1, "ahead": 0, "branch": "main"})

    def test_untracked_file_does_not_count(self):
        with open(os.path.join(self.repo, "new.txt"), "w") as f:
            f.write("x\n")
        self.assertIsNone(gitsync.check(self.repo))

    def test_unpushed_commit_counts(self):
        with open(os.path.join(self.repo, "a.txt"), "a") as f:
            f.write("two\n")
        sh(self.repo, "git", "commit", "-q", "-am", "two")
        self.assertEqual(gitsync.check(self.repo), {"dirty": 0, "ahead": 1, "branch": "main"})

    def test_branch_without_upstream_counts_all_commits(self):
        sh(self.repo, "git", "checkout", "-q", "-b", "feature")
        self.assertEqual(gitsync.check(self.repo)["ahead"], 1)

    def test_detached_head_counts_no_commits(self):
        sh(self.repo, "git", "checkout", "-q", "--detach")
        self.assertIsNone(gitsync.check(self.repo))

    def test_no_origin_is_none(self):
        sh(self.repo, "git", "remote", "remove", "origin")
        with open(os.path.join(self.repo, "a.txt"), "a") as f:
            f.write("two\n")
        self.assertIsNone(gitsync.check(self.repo))

    def test_subfolder_of_repo(self):
        sub = os.path.join(self.repo, "sub")
        os.mkdir(sub)
        with open(os.path.join(self.repo, "a.txt"), "a") as f:
            f.write("two\n")
        self.assertEqual(gitsync.check(sub)["dirty"], 1)


class CacheTests(unittest.TestCase):
    def test_get_refreshes_in_background_and_reports_changes(self):
        verdicts = {"/p": {"dirty": 1, "ahead": 0, "branch": "main"}}
        changed = []
        done = threading.Event()

        def on_change(cwd):
            changed.append(cwd)
            done.set()

        c = gitsync.Cache(on_change=on_change, ttl=1000, checker=lambda cwd: verdicts.get(cwd))
        self.assertIsNone(c.get("/p"))  # unknown yet, refresh started
        self.assertTrue(done.wait(5))
        self.assertEqual(c.get("/p"), verdicts["/p"])
        self.assertEqual(changed, ["/p"])
        # refresh with the same verdict does not call on_change again
        done.clear()
        c.refresh("/p")
        for _ in range(50):
            if "/p" not in c.inflight:
                break
            threading.Event().wait(0.02)
        self.assertEqual(changed, ["/p"])
        # a clean verdict after a dirty one is a change
        verdicts["/p"] = None
        c.refresh("/p")
        self.assertTrue(done.wait(5))
        self.assertEqual(changed, ["/p", "/p"])
        self.assertIsNone(c.get("/p"))
        self.assertIsNone(c.get(""))


if __name__ == "__main__":
    unittest.main()
