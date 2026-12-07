import json
import os
import sqlite3
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pluginstats as P
import runner


def step(tool, server, text, status=3, start=None, end=None, error=""):
    """A step_type 132 payload as agy writes it for call_mcp_tool."""
    import time
    start = start or int(time.time()) - 60
    end = end or start + 2
    def f(n, v):
        if isinstance(v, int):
            out, key = b"", n << 3
        else:
            key = (n << 3) | 2
        def var(x):
            b = b""
            while True:
                c = x & 0x7F
                x >>= 7
                if x:
                    b += bytes([c | 0x80])
                else:
                    return b + bytes([c])
        if isinstance(v, int):
            return var(key) + var(v)
        return var(key) + var(len(v)) + v
    call = f(2, b"call_mcp_tool") + f(3, json.dumps({"ServerName": server, "ToolName": tool,
                                                      "Arguments": {"q": 1}}).encode())
    five = f(4, call) + f(6, f(1, start)) + f(8, f(1, end))
    p = f(5, five) + f(140, f(2, f(1, ("Created At: x\nCompleted At: y\n" + text).encode())))
    if error:
        p += f(31, f(2, error.encode()))
    return p


class Mcp(BaseHTTPRequestHandler):
    log_message = lambda *a: None
    answer = "1 nodes"
    required_auth = None

    def do_POST(self):
        if Mcp.required_auth and self.headers.get("Authorization") != Mcp.required_auth:
            self.send_response(401)
            self.send_header("Content-Length", "12")
            self.end_headers()
            self.wfile.write(b"unauthorized")
            return
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if "id" not in req:
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        res = {"initialize": {"protocolVersion": "2025-06-18"},
               "tools/list": {"tools": [{"name": "nodes_list", "description": "List nodes"}]},
               "tools/call": {"content": [{"type": "text", "text": Mcp.answer}]}}[req["method"]]
        body = ("event: message\ndata: %s\n\n" % json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": res})).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Mcp-Session-Id", "s1")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class PluginStatsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        P.PLUGINS_DIR = os.path.join(self.tmp, "plugins")
        P.HOOKS_FILE = os.path.join(self.tmp, "hooks.json")
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Mcp)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        root = os.path.join(P.PLUGINS_DIR, "example-tools")
        os.makedirs(os.path.join(root, "skills", "tools", "scripts"))
        json.dump({"displayName": "Tools", "version": "1.0.0"}, open(os.path.join(root, "plugin.json"), "w"))
        json.dump({"mcpServers": {"tools": {"url": "http://127.0.0.1:%d/mcp" % self.srv.server_port}}},
                  open(os.path.join(root, "mcp_config.json"), "w"))
        open(os.path.join(root, "skills", "tools", "SKILL.md"), "w").write("---\nname: tools\ndescription: Nodes\n---\n")
        cli = os.path.join(root, "skills", "tools", "scripts", "tools")
        open(cli, "w").write("#!/bin/sh\n")
        os.chmod(cli, 0o755)
        json.dump({"example-tools": {"SessionStart": []}}, open(P.HOOKS_FILE, "w"))
        conv = os.path.join(self.tmp, "cli", "conversations")
        os.makedirs(conv)
        db = sqlite3.connect(os.path.join(conv, "c1.db"))
        db.execute("CREATE TABLE steps (idx INTEGER, step_type INTEGER, status INTEGER, step_payload BLOB)")
        db.executemany("INSERT INTO steps VALUES (?,?,?,?)", [
            (1, 132, 3, step("nodes_list", "example-tools_tools", "16 nodes 机器")),
            (2, 132, 7, step("node_exec", "example-tools_tools", "", status=7, error="timeout")),
            (3, 132, 2, step("node_exec", "example-tools_tools", "")),  # still running
        ])
        db.commit()
        db.close()
        self._orig_canaries = dict(P.CANARIES)
        P.CANARIES["example-tools"] = ("nodes_list", {}, P._matches(r"\b[1-9]\d* nodes\b", "no nodes"), P.CHECK_EVERY)
        self.stats = P.PluginStats(os.path.join(self.tmp, "state", "plugins.db"), [os.path.join(self.tmp, "cli")],
                                   runner.with_db, runner.Msg)

    def tearDown(self):
        P.CANARIES.clear()
        P.CANARIES.update(self._orig_canaries)
        self.srv.shutdown()

    def test_inventory(self):
        p = P.inventory()[0]
        self.assertEqual((p["name"], p["server"], p["clis"], p["hooks"]), ("example-tools", "tools", ["tools"], ["SessionStart"]))
        self.assertEqual(p["skills"], [{"name": "tools", "description": "Nodes"}])

    def test_check_judges_the_result(self):
        Mcp.answer = "16 nodes, 14 GPUs"
        c = self.stats.check("example-tools")
        self.assertTrue(c["ok"], c)
        Mcp.answer = "0 nodes"
        self.assertEqual(self.stats.check("example-tools")["error"], "no nodes")
        Mcp.answer = "Error: hub unreachable"
        self.assertFalse(self.stats.check("example-tools")["ok"])
        d = self.stats.detail("example-tools")
        self.assertEqual([c["ok"] for c in d["checks"]], [True, False, False])

    def test_scan_and_stats(self):
        self.stats.scan()
        calls = self.stats.calls("example-tools")
        self.assertEqual([(c["tool"], c["ok"]) for c in calls], [("node_exec", False), ("nodes_list", True)])
        self.assertEqual(calls[1]["secs"], 2)
        self.assertEqual(calls[1]["text"], "16 nodes 机器")
        self.assertEqual(calls[0]["error"], "timeout")
        Mcp.answer = "16 nodes"
        self.stats.check("example-tools")
        d = self.stats.detail("example-tools")
        by = {t["name"]: t for t in d["tools"]}
        self.assertEqual((by["nodes_list"]["calls"], by["node_exec"]["fails"]), (1, 1))
        self.assertFalse(by["node_exec"]["offered"])
        # The running step is read once it finishes.
        db = sqlite3.connect(os.path.join(self.tmp, "cli", "conversations", "c1.db"))
        db.execute("UPDATE steps SET status = 3, step_payload = ? WHERE idx = 3",
                   (step("node_exec", "example-tools_tools", "ok"),))
        db.commit()
        db.close()
        os.utime(os.path.join(self.tmp, "cli", "conversations", "c1.db"), (2e9, 2e9))
        self.stats.scan()
        self.assertEqual(len(self.stats.calls("example-tools")), 3)

    def test_claude_code_calls(self):
        # 2026-12-03: only agy conversations were counted, so the Tools page never showed a Claude Code agent's calls
        # (every agent on cloud-box).
        proj = os.path.join(self.tmp, "claude", "-home-x")
        os.makedirs(proj)
        path = os.path.join(proj, "s1.jsonl")

        def use(i, name, ts):
            return {"type": "assistant", "timestamp": ts, "message": {"content": [
                {"type": "tool_use", "id": "t%d" % i, "name": name, "input": {"n": i}}]}}

        def result(i, ts, text, error=False):
            return {"type": "user", "timestamp": ts, "message": {"content": [
                {"type": "tool_result", "tool_use_id": "t%d" % i, "content": [{"type": "text", "text": text}], "is_error": error}]}}

        lines = [use(1, "mcp__claude_ai_tools__nodes_list", "2026-12-03T10:00:00Z"),
                 result(1, "2026-12-03T10:00:02.500Z", "16 nodes"),
                 use(2, "mcp__plugin_example-tools_tools__node_exec", "2026-12-03T10:01:00Z"),
                 result(2, "2026-12-03T10:01:01Z", "boom", error=True),
                 use(3, "mcp__claude_ai_Notion__notion-search", "2026-12-03T10:02:00Z"),
                 result(3, "2026-12-03T10:02:01Z", "x"),
                 use(4, "mcp__tools__node_exec", "2026-12-03T10:03:00Z")]
        with open(path, "w") as f:
            f.write("".join(json.dumps(l) + "\n" for l in lines))
        stats = P.PluginStats(os.path.join(self.tmp, "state", "c.db"), [], runner.with_db, runner.Msg,
                              claude_dir=os.path.join(self.tmp, "claude"))
        stats.scan_claude()
        calls = stats.calls("example-tools")
        self.assertEqual([(c["tool"], c["ok"], c["secs"], c["error"]) for c in calls],
                         [("node_exec", False, 1.0, "boom"), ("nodes_list", True, 2.5, "")])
        # The call still waiting is read once its result is written.
        with open(path, "a") as f:
            f.write(json.dumps(result(4, "2026-12-03T10:03:04Z", "ok")) + "\n")
        os.utime(path, (2e9, 2e9))
        stats.scan_claude()
        self.assertEqual([c["secs"] for c in stats.calls("example-tools")], [4.0, 1.0, 2.5])
        self.assertEqual(stats.overview()[0]["calls"], 3)

    def test_tokens(self):
        self.assertEqual(P.tokens_of("机器学习"), 4)
        self.assertEqual(P.tokens_of("abcdefgh"), 2)

    def test_probe_passes_headers_and_supports_tools_list_only_canary(self):
        root = os.path.join(P.PLUGINS_DIR, "user-hevy")
        os.makedirs(root, exist_ok=True)
        with open(os.path.join(root, "plugin.json"), "w") as f:
            json.dump({"displayName": "Hevy", "version": "1.0.0"}, f)
        with open(os.path.join(root, "mcp_config.json"), "w") as f:
            json.dump(
                {
                    "mcpServers": {
                        "hevy": {
                            "url": "http://127.0.0.1:%d/mcp" % self.srv.server_port,
                            "headers": {"Authorization": "Bearer hevy-secret"},
                        }
                    }
                },
                f,
            )
        Mcp.required_auth = "Bearer hevy-secret"
        try:
            c = self.stats.check("user-hevy")
            self.assertTrue(c["ok"], c)
            self.assertEqual(c["tool"], "tools/list")
            # Missing or wrong header fails.
            Mcp.required_auth = "Bearer wrong"
            c2 = self.stats.check("user-hevy")
            self.assertFalse(c2["ok"], c2)
        finally:
            Mcp.required_auth = None


if __name__ == "__main__":
    unittest.main()


class PluginListTest(unittest.TestCase):
    """The Tools page lagged while every toggle and refresh ran `agy plugin list` (1.3 s each): the runner reads
    the plugin folders and agy's config.json instead and must never spawn agy for a read."""

    def test_reads_folders_and_config_without_agy(self):
        with tempfile.TemporaryDirectory() as d:
            plugins_dir = os.path.join(d, "plugins")
            for name in ("user-a", "user-b", "local"):
                os.makedirs(os.path.join(plugins_dir, name, "skills", "s1"))
                with open(os.path.join(plugins_dir, name, "plugin.json"), "w") as f:
                    json.dump({"version": "1.2.3"}, f)
                open(os.path.join(plugins_dir, name, "skills", "s1", "SKILL.md"), "w").close()
            config = os.path.join(d, "config.json")
            with open(config, "w") as f:
                json.dump({"plugins": {"user-a": {"enabled": True}, "user-b": {"enabled": False},
                                       "local": {"installedFrom": {"id": "x"}}}}, f)
            from unittest import mock
            with mock.patch.object(runner, "PLUGINS_DIR", plugins_dir), mock.patch.object(runner, "AGY_CONFIG", config), \
                    mock.patch.object(runner.subprocess, "run", side_effect=AssertionError("spawned agy")):
                got = {p["name"]: p for p in runner.plugins()}
                self.assertEqual({n: p["enabled"] for n, p in got.items()}, {"user-a": True, "user-b": False, "local": True})
                self.assertEqual(got["user-a"]["version"], "1.2.3")
                self.assertEqual(got["user-a"]["skills"], 1)
                self.assertEqual(runner.plugins_enabled(), {"user-a": True, "user-b": False, "local": True})
