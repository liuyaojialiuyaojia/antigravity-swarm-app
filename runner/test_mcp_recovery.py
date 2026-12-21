"""Simulate a dropped board tool connection without contacting a production engine."""
import io
import json
from pathlib import Path
from unittest import mock

import runner
import test_runner


class RecoveryTest(test_runner._SwarmdHTTPTestBase):
    def setUp(self):
        super().setUp()
        self.store = runner.STORE
        self.session = self._create_cli_session("recover-mcp", [])
        self.session.cwd = self.root
        self.store.mark_board(self.session.id, "monitor")
        self.log = Path(self.root) / "acp.log"
        self.log.touch()
        self.fake_acp.cwd = self.store.acp_folder(self.session.id)
        self.fake_acp.account = self.store.agy_account_of(self.session.id)
        runner.ACP.by_folder[self.store.acp_key(self.session.id)] = self.fake_acp
        for key, value in [("_agy_acp_log_path", str(self.log)),
                           ("agy_mcp_servers", [{"name": "agentix", "url": "http://localhost/mcp/test"}])]:
            patch = mock.patch.object(runner, key, return_value=value)
            patch.start()
            self.addCleanup(patch.stop)

    def fail_preload(self):
        original = self.fake_acp.call
        def call(method, *args, **kwargs):
            if method == "session/load":
                with self.log.open("a") as log:
                    log.write(runner._AGY_MCP_PRELOAD_FAIL + "\n")
            return original(method, *args, **kwargs)
        with mock.patch.object(self.fake_acp, "call", side_effect=call), \
                mock.patch.object(runner, "_AGY_MCP_PRELOAD_BACKOFFS", (0, 0, 0)):
            self.store.ensure_loaded(self.session)
        code, _, data = self.request("GET", "/v1/board")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(data)["mcp_failed"], [self.session.id])
        self.assertEqual(runner.Store().mcp_failed, {self.session.id})
        self.assertEqual([m for m, _ in self.acp_calls].count("session/load"), 4)
        self.acp_calls.clear()
        self.store.mcp_retry.clear()

    def test_idle_recovery_only_reloads_the_session_once(self):
        self.fail_preload()
        with mock.patch.object(runner, "_agentix_tools_ready", return_value=True):
            self.store._repair_mcp()
            self.store._repair_mcp()
        self.assertEqual([m for m, _ in self.acp_calls], ["session/close", "session/load"])
        self.assertTrue(all(p["sessionId"] == self.session.id for _, p in self.acp_calls))
        self.assertTrue(self.session.loaded)
        self.assertFalse(self.store.board_state()["mcp_failed"])
        self.assertFalse(runner.Store().mcp_failed)

    def test_busy_session_and_failed_probe_never_close(self):
        self.fail_preload()
        with mock.patch.object(runner, "_agentix_tools_ready", return_value=True) as probe:
            for attr in ("turn", "loading", "compacting", "question", "inflight"):
                with mock.patch.object(self.session, attr, True):
                    self.store._repair_mcp()
            probe.return_value = False
            self.store._repair_mcp()
            probe.reset_mock()
            self.store._repair_mcp()
            probe.assert_not_called()
        self.assertFalse(self.acp_calls)
        self.assertIn(self.session.id, self.store.mcp_failed)

    def test_failed_repair_backs_off_without_replaying_work(self):
        self.fail_preload()
        with mock.patch.object(runner, "_agentix_tools_ready", return_value=True), \
                mock.patch.object(runner, "_agy_mcp_preload_failed", return_value=True):
            self.store._repair_mcp()
            self.store._repair_mcp()
        self.assertEqual([m for m, _ in self.acp_calls], ["session/close", "session/load"])
        self.assertIn(self.session.id, self.store.mcp_failed)
        self.assertFalse(self.session._mcp_repairing)

    def test_missing_log_does_not_confirm_recovery(self):
        self.fail_preload()
        self.log.unlink()
        with mock.patch.object(runner, "_agentix_tools_ready", return_value=True):
            self.store._repair_mcp()
        self.assertIn(self.session.id, self.store.mcp_failed)

    def test_probe_requires_board_tools(self):
        for names, expected in [(["read"], False), (["read", "post"], True)]:
            data = json.dumps({"result": {"tools": [{"name": n} for n in names]}}).encode()
            with mock.patch.object(runner.urllib.request, "urlopen", return_value=io.BytesIO(data)) as fetch:
                self.assertEqual(runner._agentix_tools_ready(), expected)
                self.assertEqual(json.loads(fetch.call_args.args[0].data)["method"], "tools/list")
