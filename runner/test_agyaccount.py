"""Antigravity accounts: the HOME shim an extra Google login runs in, and the runner plumbing per account."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import agyaccount
import runner


class ShimTest(unittest.TestCase):
    """What the shim shares with the real home and what each account keeps to itself."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.real = os.path.join(self.tmp.name, "home")
        # A real home as the container has it: agy's data, the shared config, dotfiles and work directories.
        for rel in (".gemini/antigravity-cli/conversations", ".gemini/antigravity-cli/brain/abc",
                    ".gemini/antigravity-cli/log", ".gemini/config/plugins", ".config/antigravity",
                    ".config/op", "workspace", "artifacts", "projects/infra"):
            os.makedirs(os.path.join(self.real, rel), exist_ok=True)
        for rel, text in ((".gemini/antigravity-cli/antigravity-oauth-token", "account one"),
                          (".gemini/antigravity-cli/conversation_summaries.db", "db"),
                          (".gemini/antigravity-cli/settings.json", "{}"),
                          (".gemini/AGENTS.md", "gemini rules"),
                          (".config/antigravity/credential-user-scope", "scope-one"),
                          ("AGENTS.md", "home rules"), (".env", "KEY=1")):
            with open(os.path.join(self.real, rel), "w") as f:
                f.write(text)
        self.shim = os.path.join(self.tmp.name, "shim")
        self.acc = {"id": "antigravity-2", "name": "Antigravity 2", "usage_name": "Antigravity 2",
                    "email": "two@example.com", "home": self.shim}

    def build(self):
        agyaccount.ensure(self.acc, real=self.real)

    def test_shares_everything_but_the_login(self):
        self.build()
        shared = [("AGENTS.md", "home rules"), (".env", "KEY=1"), (".gemini/AGENTS.md", "gemini rules"),
                  (".gemini/antigravity-cli/settings.json", "{}"),
                  (".gemini/antigravity-cli/conversation_summaries.db", "db")]
        for rel, text in shared:
            path = os.path.join(self.shim, rel)
            with open(path) as f:
                self.assertEqual(f.read(), text, rel)
            # Shared through a symlink, so a write on either side is the same file.
            real = os.path.join(self.real, rel.split("/")[0])
            self.assertTrue(os.path.realpath(path).startswith(os.path.realpath(real)), rel)
        for rel in (".gemini/config", ".gemini/antigravity-cli/conversations",
                    ".gemini/antigravity-cli/brain", "workspace", "artifacts", "projects"):
            self.assertEqual(os.path.realpath(os.path.join(self.shim, rel)),
                             os.path.realpath(os.path.join(self.real, rel)), rel)

    def test_op_config_dir_is_private_and_replaces_legacy_symlink(self):
        """1Password CLI rejects a symlinked ~/.config/op; ensure() makes it a real 0700 directory."""
        op_dir = os.path.join(self.shim, ".config", "op")
        os.makedirs(os.path.dirname(op_dir), exist_ok=True)
        os.symlink(os.path.join(self.real, ".config", "op"), op_dir)
        self.assertTrue(os.path.islink(op_dir))
        self.build()
        self.assertTrue(os.path.isdir(op_dir))
        self.assertFalse(os.path.islink(op_dir))
        self.assertEqual(os.stat(op_dir).st_mode & 0o777, 0o700)

    def test_login_and_scratch_are_the_accounts_own(self):
        self.build()
        token = os.path.join(self.shim, ".gemini", "antigravity-cli", "antigravity-oauth-token")
        scope = os.path.join(self.shim, ".config", "antigravity", "credential-user-scope")
        self.assertFalse(os.path.lexists(token), "the second account starts with no login of its own")
        self.assertFalse(os.path.islink(os.path.join(self.shim, ".config", "antigravity")))
        self.assertFalse(os.path.lexists(scope))
        for rel in (".gemini/antigravity-cli/log", ".gemini/antigravity-cli/cache"):
            path = os.path.join(self.shim, rel)
            self.assertTrue(os.path.isdir(path), rel)
            self.assertFalse(os.path.islink(path), rel)
        # Writing the second login leaves the first one alone.
        with open(token, "w") as f:
            f.write("account two")
        with open(os.path.join(self.real, ".gemini/antigravity-cli/antigravity-oauth-token")) as f:
            self.assertEqual(f.read(), "account one")

    def test_the_wal_of_the_shared_database_is_not_linked(self):
        """SQLite puts -wal next to the database it opened and recreates it; a symlink there would diverge."""
        for suffix in ("-wal", "-shm"):
            with open(os.path.join(self.real, ".gemini/antigravity-cli/conversation_summaries.db" + suffix), "w") as f:
                f.write("x")
        self.build()
        for suffix in ("-wal", "-shm"):
            self.assertFalse(os.path.lexists(os.path.join(
                self.shim, ".gemini/antigravity-cli/conversation_summaries.db" + suffix)), suffix)

    def test_running_again_adds_what_the_home_gained_and_keeps_the_login(self):
        self.build()
        token = os.path.join(self.shim, ".gemini", "antigravity-cli", "antigravity-oauth-token")
        with open(token, "w") as f:
            f.write("account two")
        os.makedirs(os.path.join(self.real, "worktrees", "x"))
        with open(os.path.join(self.real, ".gitconfig"), "w") as f:
            f.write("[user]")
        self.build()
        self.assertEqual(os.path.realpath(os.path.join(self.shim, "worktrees")),
                         os.path.realpath(os.path.join(self.real, "worktrees")))
        self.assertTrue(os.path.lexists(os.path.join(self.shim, ".gitconfig")))
        with open(token) as f:
            self.assertEqual(f.read(), "account two", "a rebuild must never replace the account's login")

    def test_default_account_has_no_shim(self):
        self.assertIsNone(agyaccount.ensure({"id": "antigravity", "home": None}))


class AccountsConfigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.old = agyaccount.ACCOUNTS_FILE
        self.addCleanup(lambda: setattr(agyaccount, "ACCOUNTS_FILE", self.old))

    def write(self, data):
        path = os.path.join(self.tmp.name, "agy-accounts.json")
        with open(path, "w") as f:
            json.dump(data, f)
        agyaccount.ACCOUNTS_FILE = path

    def test_one_account_on_the_real_home_when_the_config_is_missing(self):
        agyaccount.ACCOUNTS_FILE = os.path.join(self.tmp.name, "missing.json")
        accts = agyaccount.accounts()
        self.assertEqual([a["id"] for a in accts], ["antigravity"])
        self.assertEqual(agyaccount.home(), agyaccount.HOME)
        self.assertEqual(agyaccount.home("antigravity-2"), agyaccount.HOME)
        self.assertNotIn("HOME", {k: v for k, v in agyaccount.env().items() if k == "HOME"
                                  and v != os.environ.get("HOME")})

    def test_each_account_gets_its_own_home_socket_and_log_directory(self):
        shim = os.path.join(self.tmp.name, "two")
        self.write([{"id": "antigravity", "name": "Antigravity 1", "email": "one@example.com"},
                    {"id": "antigravity-2", "name": "Antigravity 2", "email": "two@example.com", "home": shim}])
        self.assertEqual([a["id"] for a in agyaccount.accounts()], ["antigravity", "antigravity-2"])
        self.assertEqual(agyaccount.home("antigravity-2"), shim)
        self.assertEqual(agyaccount.home("antigravity"), agyaccount.HOME)
        self.assertEqual(agyaccount.by_id("agy")["id"], "antigravity")
        self.assertEqual(agyaccount.by_id("nope")["id"], "antigravity", "an unknown id falls back to the default")
        self.assertIsNone(agyaccount.find("nope"), "find() returns None for an unconfigured account")
        self.assertEqual(agyaccount.find("antigravity-2")["id"], "antigravity-2")
        self.assertEqual(agyaccount.env("antigravity-2")["HOME"], shim)
        self.assertNotEqual(agyaccount.env("antigravity")["HOME"], shim)
        # The default account keeps the plain folder hash, so hosts of an older runner are still adopted.
        self.assertEqual(runner.acp_socket("/home/x/work"), runner.acp_socket("/home/x/work", "antigravity"))
        self.assertNotEqual(runner.acp_socket("/home/x/work", "antigravity-2"),
                            runner.acp_socket("/home/x/work", "antigravity"))
        self.assertTrue(runner.agy_log_dir("antigravity-2").startswith(shim))

    def test_the_pool_keys_a_process_by_account_and_folder(self):
        shim = os.path.join(self.tmp.name, "two")
        self.write([{"id": "antigravity"}, {"id": "antigravity-2", "home": shim}])
        one = runner.AcpPool.key("/home/x/work", "antigravity")
        two = runner.AcpPool.key("/home/x/work", "antigravity-2")
        self.assertNotEqual(one, two)
        self.assertEqual(one[1], two[1])
        self.assertEqual(runner.AcpPool.key(one), one, "a key passes through unchanged")
        self.assertEqual(runner.AcpPool.key("/home/x/work"), one, "no account means the default one")


class UsageAccountsTest(unittest.TestCase):
    def test_usage_fills_missing_email_from_the_same_status_as_the_plan(self):
        status = {"email": "one@example.com", "userTier": {"name": "Ultra"}}
        quota = {"response": {"groups": [{"displayName": "Gemini", "buckets": [
            {"bucketId": "gemini-weekly", "window": "weekly", "remainingFraction": 0.24}]}]}}
        for configured, reply, expected, plan in [
            ("", {"userStatus": status}, "one@example.com", "Ultra"),
            ("two@example.com", {"userStatus": status}, "two@example.com", "Ultra"),
            ("", {"userStatus": {"planStatus": {"planInfo": {"planName": "Pro"}}}}, "", "Pro"),
            ("", runner.AcpError("unavailable"), "", None),
        ]:
            account = dict(agyaccount.DEFAULT, email=configured)
            with self.subTest(email=expected, plan=plan), patch.object(runner, "claude_accounts", return_value=[]), \
                    patch.object(runner.codex_engine, "codex_accounts", return_value=[]), \
                    patch.object(agyaccount, "accounts", return_value=[account]), \
                    patch.object(runner, "language_server", side_effect=[quota, reply]) as rpc:
                row, = runner.usage()["accounts"]
                self.assertEqual((row["email"], row["plan"]), (expected, plan))
                self.assertEqual(row["limits"][0]["remaining"], 0.24)
                rpc.assert_called_with("GetUserStatus", {}, timeout=10, account="antigravity")

    def test_each_antigravity_account_reports_its_own_quota(self):
        groups = [{"name": "Gemini Models", "models": "Gemini 4 Neon",
                   "buckets": [{"id": "gemini-weekly", "window": "weekly", "remaining": 0.24, "reset": 1}]}]
        acc = runner.antigravity_account(groups, plan="Google AI Pro", name="Antigravity 2",
                                         email="two@example.com")
        self.assertEqual(acc["name"], "Antigravity 2")
        self.assertEqual(acc["kind"], "antigravity")
        self.assertEqual(acc["email"], "two@example.com")
        self.assertEqual(acc["plan"], "Google AI Pro")
        self.assertTrue(acc["note"].startswith("two@example.com"), acc["note"])
        self.assertEqual(acc["limits"][0]["remaining"], 0.24)
        self.assertTrue(acc["limits"][0]["key"])


class LanguageServerCsrfTest(unittest.TestCase):
    """agy 1.6 answers 401 without the CSRF token it publishes in daemon/cli_<port>.json."""

    def setUp(self):
        import http.server
        import threading
        seen = self.seen = []

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                seen.append(self.headers.get("x-codeium-csrf-token"))
                ok = self.headers.get("x-codeium-csrf-token") == "tok-123"
                body = b'{"response": {"groups": []}}' if ok else b'{"code": "unauthenticated"}'
                self.send_response(200 if ok else 401)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.port = self.server.server_address[1]
        self.home = tempfile.mkdtemp()
        self.daemon = os.path.join(self.home, ".gemini", "antigravity-cli", "daemon")
        os.makedirs(self.daemon)
        acp = type("A", (), {"pid": 4242, "alive": lambda self: True})()
        self.patches = [patch.object(runner, "HOME", self.home),
                        patch.dict(runner._AGY_CLI_CACHE, {}, clear=True),
                        patch.object(runner.ACP, "get", return_value=acp),
                        patch.object(agyaccount, "accounts", return_value=[dict(agyaccount.DEFAULT)]),
                        patch.dict(runner.LS_PORT, {}, clear=True)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.home, ignore_errors=True)

    def test_sends_the_token_from_the_discovery_file_of_its_pid(self):
        with open(os.path.join(self.daemon, "cli_1.json"), "w") as f:
            json.dump({"pid": 999, "httpPort": 1, "csrfToken": "other"}, f)
        with open(os.path.join(self.daemon, "cli_%d.json" % self.port), "w") as f:
            json.dump({"pid": 4242, "httpPort": self.port, "csrfToken": "tok-123"}, f)
        self.assertEqual(runner.language_server("RetrieveUserQuotaSummary", {}), {"response": {"groups": []}})
        self.assertEqual(self.seen, ["tok-123"])

    def test_a_refusal_without_token_says_so(self):
        runner.LS_PORT[4242] = self.port
        with self.assertRaisesRegex(runner.AgyMissingCsrf, "CSRF"):
            runner.language_server("RetrieveUserQuotaSummary", {})

    def test_rejected_token_does_not_start_cli(self):
        with open(os.path.join(self.daemon, "cli_%d.json" % self.port), "w") as f:
            json.dump({"pid": 4242, "httpPort": self.port, "csrfToken": "invalid"}, f)
        with patch.object(runner, "_agy_cli_usage") as cli, patch.object(runner, "claude_accounts", return_value=[]), \
                patch.object(runner.codex_engine, "codex_accounts", return_value=[]):
            row, = runner.usage()["accounts"]
            self.assertIn("token rejected", row["error"])
            cli.assert_not_called()

    def test_cli_fallback_uses_same_home_and_reports_email_and_limits(self):
        runner.LS_PORT[4242] = self.port
        group = {"name": "Gemini Models", "description": "Models: Gemini 4", "buckets": [
            {"id": "gemini-weekly", "window": "weekly", "remaining_fraction": 0.25,
             "reset_time": "2026-12-24T10:02:56Z"},
            {"id": "gemini-5h", "window": "5h", "remaining_fraction": 0, "disabled": True}]}
        payload = {"status": "SUCCESS", "command": {"name": "usage", "data": {"groups": [group]}}}

        def run(cmd, **kw):
            self.assertEqual(kw["env"]["HOME"], self.home)
            self.assertEqual(kw["env"]["HTTPS_PROXY"], "http://proxy")
            self.assertEqual(kw["stdin"], subprocess.DEVNULL)
            out = {("usage", "--json"): json.dumps(payload),
                   ("login", "--status"): "Signed in as one@example.org (Google OAuth)."}
            return subprocess.CompletedProcess(cmd, 0, out[tuple(cmd[1:])])

        with patch.object(runner, "claude_accounts", return_value=[]), \
                patch.object(runner.codex_engine, "codex_accounts", return_value=[]), \
                patch.object(runner, "ENV", {"HOME": self.home, "HTTPS_PROXY": "http://proxy"}), \
                patch.object(subprocess, "run", side_effect=run):
            row, = runner.usage()["accounts"]
            self.assertEqual((row["email"], row["plan"]), ("one@example.org", None))
            week, hours = row["limits"]
            self.assertEqual((week["remaining"], week["reset"], week["key"]), (0.25, 1798106576, True))
            self.assertEqual((hours["remaining"], hours["disabled"]), (0, True))
            with self.assertRaisesRegex(runner.AcpError, "does not match"):
                runner._agy_cli_usage(dict(agyaccount.DEFAULT, email="two@example.org"))
            group["buckets"] = []
            with self.assertRaisesRegex(runner.AcpError, "invalid agy usage"):
                runner._agy_cli_usage(agyaccount.DEFAULT)

    def test_cli_timeout_is_an_account_error(self):
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("agy", 6)):
            with self.assertRaisesRegex(runner.AcpError, "usage timed out"):
                runner._agy_cli_usage(agyaccount.DEFAULT)

    def test_only_success_is_reused_and_only_until_login_or_interval_changes(self):
        acc = dict(agyaccount.DEFAULT, home=self.home)
        fetch = runner._cached_agy_cli_usage
        with patch.object(runner, "_agy_cli_usage", side_effect=[runner.AcpError("timeout"), 1, 2, 3, 4]) as cli, \
                patch.object(runner.time, "monotonic", return_value=100) as clock:
            with self.assertRaises(runner.AcpError):
                fetch(acc)
            self.assertEqual(fetch(acc), 1)
            clock.return_value = 159
            self.assertEqual(fetch(acc), 1)
            clock.return_value = 160
            self.assertEqual(fetch(acc), 2)
            token = os.path.join(self.daemon, "..", "antigravity-oauth-token-unified")
            with open(token, "w") as f:
                f.write("new login")
            self.assertEqual(fetch(acc), 3)
            self.assertEqual(fetch(dict(acc, email="other@example.org")), 4)
            self.assertEqual(cli.call_count, 5)


if __name__ == "__main__":
    unittest.main()
