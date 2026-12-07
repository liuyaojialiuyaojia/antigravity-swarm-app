import base64
import http.client
import json
import os
from urllib.parse import quote
import sqlite3
import subprocess
import shutil
import struct
import tempfile
import threading
import time
import types
import unittest
from unittest import mock
import urllib.parse
import zlib
from http.server import ThreadingHTTPServer

import agyaccount
import runner

# Never let unit tests register fake sessions onto live production swarmd via ~/.config/agentix/runner.key.
runner.ask_swarmd = lambda body: None


def _varint(value):
    out = bytearray()
    v = int(value)
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _pb_varint(field, value):
    return _varint((field << 3) | 0) + _varint(value)


def _pb_bytes(field, data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    return _varint((field << 3) | 2) + _varint(len(data)) + data


def _make_png(rgb=(255, 0, 0)):
    w = h = 4
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def _make_jpeg_bytes():
    return b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"


def _make_webp_bytes():
    return b"RIFF\x10\x00\x00\x00WEBPVP8 \x04\x00\x00\x00\x00\x00\x00\x00"


def _make_user_step(text="", medias=None, ts=1795220138):
    # f5.f1.f1 = timestamp
    meta = _pb_bytes(1, _pb_varint(1, ts))
    u_parts = []
    if text:
        u_parts.append(_pb_bytes(2, text))
    for m in medias or []:
        m_parts = []
        if "mime" in m and m["mime"] is not None:
            m_parts.append(_pb_bytes(1, m["mime"]))
        if "inline" in m and m["inline"] is not None:
            m_parts.append(_pb_bytes(2, m["inline"]))
        if "name" in m and m["name"] is not None:
            m_parts.append(_pb_bytes(4, m["name"]))
        if "path" in m and m["path"] is not None:
            m_parts.append(_pb_bytes(5, m["path"]))
        if "thumb" in m and m["thumb"] is not None:
            m_parts.append(_pb_bytes(6, m["thumb"]))
        u_parts.append(_pb_bytes(9, b"".join(m_parts)))
    return _pb_varint(1, 14) + _pb_varint(4, 3) + _pb_bytes(5, meta) + _pb_bytes(19, b"".join(u_parts))


def _make_planner_step(thought="", answer="", ts=1795220140):
    meta = _pb_bytes(1, _pb_varint(1, ts))
    p_parts = []
    if answer:
        p_parts.append(_pb_bytes(1, answer))
    if thought:
        p_parts.append(_pb_bytes(3, thought))
    return _pb_varint(1, 15) + _pb_varint(4, 3) + _pb_bytes(5, meta) + _pb_bytes(20, b"".join(p_parts))


def _make_tool_step(name="run_command", args=None, verb="Ran", icon="terminal", summary="echo hi",
                    command=None, cwd="/tmp", output="ok", exit_code=0, ts=1795220142, times=None):
    call = _pb_bytes(2, name) + _pb_bytes(3, json.dumps(args or {}))
    meta = _pb_bytes(1, _pb_varint(1, ts)) + _pb_bytes(4, call)
    for field, (sec, nanos) in (times or {}).items():
        meta += _pb_bytes(field, _pb_varint(1, sec) + _pb_varint(2, nanos))
    render_parts = [
        _pb_bytes(5, verb),
        _pb_bytes(6, icon),
        _pb_bytes(9, summary),
    ]
    if command is not None:
        cmd = _pb_bytes(1, command) + _pb_bytes(2, cwd) + _pb_varint(3, exit_code) + _pb_bytes(4, output)
        render_parts.append(_pb_bytes(10, _pb_bytes(3, cmd)))
    else:
        render_parts.append(_pb_bytes(10, _pb_bytes(1, output)))
    result = _pb_bytes(1, output) + _pb_bytes(3, b"".join(render_parts))
    return _pb_varint(1, 132) + _pb_varint(4, 3) + _pb_bytes(5, meta) + _pb_bytes(140, _pb_bytes(2, result))


def _write_db(path, steps):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    con = sqlite3.connect(path)
    try:
        con.execute("create table if not exists steps (idx integer primary key, step_type integer, status integer, step_payload blob)")
        con.executemany("insert or replace into steps (idx, step_type, status, step_payload) values (?, ?, ?, ?)", steps)
        con.commit()
    finally:
        con.close()


class _SwarmdHTTPTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.cli_dir = os.path.join(self.root, "antigravity-cli")
        self.state_dir = os.path.join(self.root, "runner-state")
        self.artifacts_dir = os.path.join(self.root, "artifacts")
        self.uploads_dir = os.path.join(self.state_dir, "uploads")
        os.makedirs(os.path.join(self.cli_dir, "conversations"), exist_ok=True)
        os.makedirs(self.uploads_dir, exist_ok=True)

        self._orig = {
            "DIRS": runner.DIRS,
            "STATE": runner.STATE,
            "ARTIFACTS": runner.ARTIFACTS,
            "AUTHORED": runner.AUTHORED,
            "_authored": runner._authored,
            "UPLOADS": runner.UPLOADS,
            "MODELS_CACHE": runner.MODELS_CACHE,
            "ORGANIZE": runner.ORGANIZE,
            "BOARD_SESSIONS": runner.BOARD_SESSIONS,
            "GROUPS": runner.GROUPS,
            "SETTINGS_FILE": runner.SETTINGS_FILE,
            "INSTRUCTIONS_FILE": runner.INSTRUCTIONS_FILE,
            "RULES_DIR": runner.RULES_DIR,
            "TELEMETRY": runner.TELEMETRY,
            "STORE": runner.STORE,
            "ACP": runner.ACP,
            "EVENTS": runner.EVENTS,
            "now": runner.now,
        }

        runner.DIRS = {"cli": self.cli_dir}
        runner.STATE = self.state_dir
        runner.ARTIFACTS = self.artifacts_dir
        runner.AUTHORED, runner._authored = os.path.join(self.state_dir, "authored.json"), None
        runner.UPLOADS = self.uploads_dir
        runner.MODELS_CACHE = os.path.join(self.state_dir, "models.json")
        runner.ORGANIZE = os.path.join(self.state_dir, "organize.json")
        runner.BOARD_SESSIONS = os.path.join(self.state_dir, "board.json")
        runner.GROUPS = os.path.join(self.state_dir, "groups.json")
        runner.SETTINGS_FILE = os.path.join(self.cli_dir, "settings.json")
        runner.INSTRUCTIONS_FILE = os.path.join(self.state_dir, "gemini", "AGENTS.md")
        runner.AGENTIX_INSTRUCTIONS_FILE = os.path.join(self.state_dir, "home", "AGENTS.md")
        runner.CLAUDE_INSTRUCTIONS_FILE = os.path.join(self.state_dir, "claude", "CLAUDE.md")
        runner.RULES_DIR = os.path.join(self.state_dir, "gemini", "config", "rules")
        runner.TELEMETRY = runner.Telemetry(os.path.join(self.state_dir, "telemetry.db"))
        runner.EVENTS = runner.Events()
        runner.STORE = runner.Store()

        self.acp_calls = []
        self.acp_notifies = []
        fake_acp = runner.Acp(runner.STORE.on_notify, runner.STORE.on_request)
        fake_acp.caps = {"image": True, "audio": False, "embeddedContext": True}
        fake_acp.ready.set()

        def fake_call(method, params, timeout=600, ready=True):
            self.acp_calls.append((method, params))
            if method == "session/load":
                return {}
            return {"stopReason": "end_turn"}

        def fake_notify(method, params):
            self.acp_notifies.append((method, params))

        fake_acp.call = fake_call
        fake_acp.notify = fake_notify
        pool = runner.AcpPool(runner.STORE.on_notify, runner.STORE.on_request)
        pool.get = lambda folder, adopted=False, account=None: fake_acp
        pool.procs = lambda: [fake_acp]
        self.fake_acp = fake_acp
        runner.ACP = pool

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), runner.Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        for k, v in self._orig.items():
            setattr(runner, k, v)
        self.tmp.cleanup()

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            hdrs = dict(headers or {})
            if body is not None and isinstance(body, (dict, list)):
                body = json.dumps(body).encode("utf-8")
                hdrs.setdefault("Content-Type", "application/json")
            conn.request(method, path, body=body, headers=hdrs)
            resp = conn.getresponse()
            data = resp.read()
            return resp.status, dict(resp.getheaders()), data
        finally:
            conn.close()

    def test_workers_share_their_coordinators_agy_process(self):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, True)
        a, b, c = (os.path.join(root, n) for n in ("a", "b", "c"))
        for d in (a, b, c):
            os.makedirs(d)
        coord = runner.STORE.get("coord-1", "cli")
        coord.cwd = a
        worker = runner.STORE.get("worker-1", "cli")
        worker.meta["parent"] = "coord-1"
        worker.meta["cwd"] = "/home/x/.gemini/antigravity-cli/worktrees/coord-1/swarm-w1-a"
        other = runner.STORE.get("chat-2", "cli")
        other.cwd = b
        self.assertEqual(runner.STORE.acp_folder("worker-1"), a)
        self.assertEqual(runner.STORE.acp_folder("chat-2"), b)
        self.assertEqual(runner.STORE.acp_folder(None, c), c)
        self.assertEqual(runner.STORE.acp_folder("unknown"), runner.HOME)

    def test_image_meta_reads_size_and_orientation(self):
        png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + struct.pack(">II", 640, 480) + b"\x08\x02\x00\x00\x00"
        meta = runner.image_meta(png)
        self.assertEqual((meta["w"], meta["h"]), (640, 480))
        self.assertEqual(len(meta["key"]), 24)
        exif = b"Exif\0\0II*\0" + struct.pack("<IH", 8, 1) + struct.pack("<HHIHH", 0x0112, 3, 1, 6, 0) + b"\0" * 4
        jpeg = (b"\xff\xd8\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif +
                b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, 300, 400, 3) + b"\0" * 3 + b"\xff\xd9")
        self.assertEqual(runner.image_size(jpeg), (300, 400))
        self.assertIsNone(runner.image_size(b"not an image"))

    def test_local_file_reads_text_by_path(self):
        path = os.path.join(self.tmp.name, "rules dir", "style.md")
        os.makedirs(os.path.dirname(path))
        with open(path, "w") as f:
            f.write("one\ntwo\n")
        status, _, data = self.request("GET", "/v1/file?path=" + quote(path))
        self.assertEqual(status, 200)
        body = json.loads(data)
        self.assertEqual(body["text"], "one\ntwo\n")
        self.assertEqual(body["name"], "style.md")
        self.assertFalse(body["truncated"])
        status, _, data = self.request("GET", "/v1/file?path=" + quote("file://" + quote(path)))
        self.assertEqual(json.loads(data)["text"], "one\ntwo\n")
        status, _, _ = self.request("GET", "/v1/file?path=" + quote(path + ".missing"))
        self.assertEqual(status, 404)
        with open(path, "wb") as f:
            f.write(b"\x00\x01binary")
        status, _, data = self.request("GET", "/v1/file?path=" + quote(path))
        self.assertEqual(status, 200)
        body = json.loads(data)
        self.assertTrue(body["binary"])
        self.assertEqual(body["text"], "")
        self.assertEqual(body["size"], 8)
        png = os.path.join(self.tmp.name, "draft.png")
        with open(png, "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\n\x00\x00")
        body = json.loads(self.request("GET", "/v1/file?path=" + quote(png))[2])
        self.assertEqual(body["mime"], "image/png")
        status, headers, data = self.request("GET", "/v1/fs" + quote(png))
        self.assertEqual(headers.get("Content-Type"), "image/png")
        self.assertTrue(data.startswith(b"\x89PNG"))

    def test_fs_serves_files_by_path(self):
        site = os.path.join(self.tmp.name, "my site")
        os.makedirs(os.path.join(site, "js"))
        with open(os.path.join(site, "index.html"), "w") as f:
            f.write("<script src='js/app.js'></script>")
        with open(os.path.join(site, "js", "app.js"), "w") as f:
            f.write("fetch('http://localhost:8000/api')")
        base = "/v1/fs" + quote(site)
        status, headers, data = self.request("GET", base + "/index.html")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("Content-Type"))
        self.assertIn(b"js/app.js", data)
        status, headers, data = self.request("GET", base + "/js/app.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", headers.get("Content-Type"))
        status, headers, _ = self.request("GET", base)
        self.assertEqual(status, 301)
        self.assertEqual(headers.get("Location"), base + "/")
        status, _, data = self.request("GET", base + "/")
        self.assertEqual(status, 200)
        self.assertIn(b"js/app.js", data)
        status, _, _ = self.request("GET", base + "/missing.html")
        self.assertEqual(status, 404)

    def test_instructions_round_trip(self):
        status, _, data = self.request("GET", "/v1/instructions")
        self.assertEqual(status, 200)
        parsed = json.loads(data)
        self.assertEqual(parsed["target"], "gemini")
        self.assertEqual(parsed["text"], "")
        self.assertEqual(set(parsed["items"]), {"agentix", "gemini", "claude"})

        status, _, data = self.request("POST", "/v1/instructions", {"text": "Reply in Chinese.\r\nBe brief."})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)["text"], "Reply in Chinese.\nBe brief.")
        with open(runner.INSTRUCTIONS_FILE) as f:
            self.assertEqual(f.read(), "Reply in Chinese.\nBe brief.")

        # Target-scoped read/write for agentix and claude (query param and body target).
        status, _, data = self.request("POST", "/v1/instructions?target=agentix", {"text": "Shared cloud manual.\r\n"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)["target"], "agentix")
        with open(runner.AGENTIX_INSTRUCTIONS_FILE) as f:
            self.assertEqual(f.read(), "Shared cloud manual.\n")

        status, _, data = self.request("POST", "/v1/instructions", {"target": "claude", "text": "Use wt open."})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)["target"], "claude")
        with open(runner.CLAUDE_INSTRUCTIONS_FILE) as f:
            self.assertEqual(f.read(), "Use wt open.")

        # Default GET returns Gemini at top level and all three under `items`.
        all_res = json.loads(self.request("GET", "/v1/instructions")[2])
        self.assertEqual(all_res["text"], "Reply in Chinese.\nBe brief.")
        self.assertEqual(all_res["items"]["agentix"]["text"], "Shared cloud manual.\n")
        self.assertEqual(all_res["items"]["gemini"]["text"], "Reply in Chinese.\nBe brief.")
        self.assertEqual(all_res["items"]["claude"]["text"], "Use wt open.")
        self.assertEqual(json.loads(self.request("GET", "/v1/instructions?target=agentix")[2])["text"], "Shared cloud manual.\n")
        self.assertEqual(json.loads(self.request("GET", "/v1/instructions?target=claude")[2])["text"], "Use wt open.")

        # Unknown target -> 400.
        self.assertEqual(self.request("GET", "/v1/instructions?target=bogus")[0], 400)
        self.assertEqual(self.request("POST", "/v1/instructions?target=bogus", {"text": "x"})[0], 400)

        status, _, _ = self.request("POST", "/v1/instructions", {"text": "x" * (runner.INSTRUCTIONS_MAX + 1)})
        self.assertEqual(status, 400)
        status, _, data = self.request("POST", "/v1/instructions", {"text": "  \n"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)["text"], "")
        self.assertFalse(os.path.exists(runner.INSTRUCTIONS_FILE))
        # Clearing gemini leaves agentix and claude untouched.
        self.assertTrue(os.path.exists(runner.AGENTIX_INSTRUCTIONS_FILE))
        self.assertTrue(os.path.exists(runner.CLAUDE_INSTRUCTIONS_FILE))

    def test_rules(self):
        status, _, data = self.request("GET", "/v1/rules")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)["rules"], [])
        os.makedirs(runner.RULES_DIR)
        with open(os.path.join(runner.RULES_DIR, "coordinator.md"), "w") as f:
            f.write("---\ntrigger: always_on\ndescription: swarm\n---\n# Coordinator\nBe brief.\n")
        with open(os.path.join(runner.RULES_DIR, "plain.md"), "w") as f:
            f.write("No frontmatter.\n")
        with open(os.path.join(runner.RULES_DIR, "notes.txt"), "w") as f:
            f.write("ignored")
        listed = json.loads(self.request("GET", "/v1/rules")[2])["rules"]
        self.assertEqual([(r["name"], r["trigger"]) for r in listed], [("coordinator.md", "always_on"), ("plain.md", "")])

        got = json.loads(self.request("GET", "/v1/rules/coordinator.md")[2])
        self.assertEqual(got["body"], "# Coordinator\nBe brief.\n")
        # Editing the body keeps the frontmatter, other keys included.
        status, _, data = self.request("POST", "/v1/rules/coordinator.md", {"body": "Be briefer.\r\n"})
        self.assertEqual(status, 200)
        with open(os.path.join(runner.RULES_DIR, "coordinator.md")) as f:
            self.assertEqual(f.read(), "---\ntrigger: always_on\ndescription: swarm\n---\n\nBe briefer.\n")
        # Turning the trigger off removes only that key; on a file without frontmatter it adds one.
        self.request("POST", "/v1/rules/coordinator.md", {"trigger": ""})
        with open(os.path.join(runner.RULES_DIR, "coordinator.md")) as f:
            self.assertEqual(f.read(), "---\ndescription: swarm\n---\n\nBe briefer.\n")
        got = json.loads(self.request("POST", "/v1/rules/plain.md", {"trigger": "always_on"})[2])
        self.assertEqual((got["trigger"], got["body"]), ("always_on", "No frontmatter.\n"))
        got = json.loads(self.request("POST", "/v1/rules/plain.md", {"trigger": ""})[2])
        with open(os.path.join(runner.RULES_DIR, "plain.md")) as f:
            self.assertEqual(f.read(), "No frontmatter.\n")

        # Create: always on by default, refused when the name is taken; updating a missing file is 404.
        status, _, data = self.request("POST", "/v1/rules/style", {"create": True, "body": "Hi"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)["name"], "style.md")
        with open(os.path.join(runner.RULES_DIR, "style.md")) as f:
            self.assertEqual(f.read(), "---\ntrigger: always_on\n---\n\nHi")
        self.assertEqual(self.request("POST", "/v1/rules/style.md", {"create": True})[0], 400)
        self.assertEqual(self.request("POST", "/v1/rules/missing.md", {"body": "x"})[0], 404)
        self.assertEqual(self.request("POST", "/v1/rules/..%2Fescape.md", {"create": True})[0], 400)
        self.assertEqual(self.request("POST", "/v1/rules/big.md", {"create": True, "body": "x" * runner.INSTRUCTIONS_MAX})[0], 400)

        # Delete into the runner's own folder.
        status, _, data = self.request("DELETE", "/v1/rules/style.md")
        self.assertEqual(status, 200)
        self.assertEqual([r["name"] for r in json.loads(data)["rules"]], ["coordinator.md", "plain.md"])
        trashed = os.listdir(os.path.join(runner.STATE, "deleted-rules"))
        self.assertEqual(len(trashed), 1)
        self.assertTrue(trashed[0].endswith("-style.md"))
        self.assertEqual(self.request("DELETE", "/v1/rules/voice.md")[0], 404)

    def _create_cli_session(self, sid, steps):
        db_path = os.path.join(self.cli_dir, "conversations", sid + ".db")
        _write_db(db_path, steps)
        return runner.STORE.get(sid, "cli")


class BootWithSavedGroupsTest(unittest.TestCase):
    def test_runner_starts_with_a_saved_group(self):
        """A saved group whose members name a model is shown at start: that resolves the model through STORE, so it
        must run after STORE exists (it ran inside Store() and every runner with a saved group crashed on import)."""
        import subprocess
        import sys
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        groups = os.path.join(home, os.path.relpath(runner.GROUPS, runner.HOME))
        os.makedirs(os.path.dirname(groups), exist_ok=True)
        with open(groups, "w", encoding="utf-8") as f:
            json.dump({"lead": {"session": "boot-lead-1", "title": "Lead", "model": "gemini-4-neon-high",
                                "members": [{"name": "w", "session": "boot-worker-1", "model": "claude-sonnet-5"}]}}, f)
        out = subprocess.run([sys.executable, "-W", "ignore", "-c", "import runner; print(sorted(runner.STORE.swarms))"],
                             cwd=os.path.dirname(os.path.abspath(runner.__file__)), env=dict(os.environ, HOME=home),
                             capture_output=True, text=True, timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr[-2000:])
        self.assertIn("boot-lead-1", out.stdout)


class OpenFilesTest(unittest.TestCase):
    def test_the_runner_lifts_a_launchd_sized_limit_on_open_files(self):
        # 256 open files (launchd's default on a Mac) ran out on 2026-12-03 and the board took new agents for strangers.
        import resource
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        self.addCleanup(resource.setrlimit, resource.RLIMIT_NOFILE, (soft, hard))
        resource.setrlimit(resource.RLIMIT_NOFILE, (256, hard))
        runner.raise_open_files()
        lifted = resource.getrlimit(resource.RLIMIT_NOFILE)[0]
        self.assertGreaterEqual(lifted, min(hard, 10240) if hard != resource.RLIM_INFINITY else 10240)


class BoardAgentShapesTest(unittest.TestCase):
    WAKE = ("# New board posts for you, lead. Answer on the board with the post tool; your final message goes to the user, not to the board.\n"
            "channel: /lead\nhead: 18\nposts:\n  - seq: 17\n    channel: /lead\n    from: parser\n    ts: 2026-11-29 14:48\n"
            '    text: "@lead 12+30 = 42 (re #16)"\n  - seq: 18\n    channel: /lead/x\n    from: tester\n    ts: 2026-11-29 14:49\n'
            "    text: |-\n      @lead two lines\n\n      second: here\nmore: false")

    def test_woken_input_becomes_messages_from_the_senders(self):
        items = runner.board_input({"id": "s4", "kind": "user", "text": self.WAKE, "ts": 5, "ord": 16})
        self.assertEqual([(i["id"], i["kind"], i["sender"], i["seq"], i["text"]) for i in items],
                         [("s4", "inbox", "parser", 17, "@lead 12+30 = 42 (re #16)"),
                          ("s4p1", "inbox", "tester", 18, "@lead two lines\n\nsecond: here")])
        first = runner.board_input({"id": "s0", "kind": "user", "text": "do it\n\n<agentix-instructions>\nYou are lead\n</agentix-instructions>"})
        self.assertEqual(first, [{"id": "s0", "kind": "user", "text": "do it"}])
        hooked = runner.board_input({"id": "s0", "kind": "user", "text": "do it\n\n<mcp-instructions>\n## agentix\nYou are lead\n</mcp-instructions>"})
        self.assertEqual(hooked, [{"id": "s0", "kind": "user", "text": "do it"}])
        # swarmd names every post of a wake by its channel (ref: channel#n).
        woken = ("# New board posts for you, work. Answer on the board with the post tool; your final message goes to the user, not to the board.\n"
                 "posts:\n  - ref: work#1384\n    from: hard-env-15-accept\n    ts: 2026-11-30 09:26\n"
                 '    title: "高难环境终局 603 题"\n    text: |-\n      @work 清零\n\n      细节\n'
                 "  - ref: dx-km#3\n    from: dx-km-watch\n    ts: 2026-11-30 09:27\n    text: \"@work ok\"\nmore: false")
        items = runner.board_input({"id": "s9", "kind": "user", "text": woken, "ts": 5, "ord": 16})
        self.assertEqual([(i["kind"], i["sender"], i["seq"], i.get("title"), i["text"]) for i in items],
                         [("inbox", "hard-env-15-accept", 1384, "高难环境终局 603 题", "@work 清零\n\n细节"),
                          ("inbox", "dx-km-watch", 3, None, "@work ok")])
        plain = {"id": "s1", "kind": "user", "text": "hello"}
        self.assertIs(runner.board_input(plain)[0], plain)

    def test_runner_notice_opens_its_own_turn(self):
        # app-bugs#45: after agy restarted, the runner's "set your schedules again" notice woke the agent, which
        # answered NO_REPLY. As a note it joined the turn of the user's question, and the app hid that turn's reply.
        notice = runner.RUNNER_NOTE + "agy 在 16:46 重启，你设的定时任务都停了。请现在用 schedule 把下面这些重新设上：\n- schedule {}"
        [item] = runner.board_input({"id": "s3054", "kind": "user", "text": notice, "ts": 5, "ord": 16})
        self.assertEqual((item["kind"], item["sender"]), ("inbox", "agentix"))
        self.assertTrue(item["text"].startswith("agy 在 16:46 重启"))

    MD_WAKE = ("New posts for you on the board, work. Answer on the board with the post tool; your final message goes to the user, not to the board.\n\n"
               "## work#1384 高难环境终局 603 题\nFrom hard-env-15-accept to work, 2026-11-30 09:26\n\n"
               "清零\n\n## 细节\n- a: b\n\n"
               "## dx-km#3\nFrom dx-km-watch, 2026-11-30 09:27\n\n@work ok\n\n"
               "More posts came than fit here: read their channels for the rest.")

    def test_markdown_wake_becomes_messages_from_the_senders(self):
        items = runner.board_input({"id": "s9", "kind": "user", "text": self.MD_WAKE, "ts": 5, "ord": 16})
        self.assertEqual([(i["id"], i["sender"], i["seq"], i.get("title"), i["text"]) for i in items],
                         [("s9", "hard-env-15-accept", 1384, "高难环境终局 603 题", "清零\n\n## 细节\n- a: b"),
                          ("s9p1", "dx-km-watch", 3, None, "@work ok")])
        read = ("# login-timeout\n\nAll 2 posts.\n\n## #1 排查\nFrom lead to parser, 2026-11-30 16:06\n\nFind it.\n\n"
                "## #2 根因\nFrom parser to lead, 2026-11-30 16:08\n\nPool is 4.\n\nMore posts follow: read again with since=2.")
        shown = runner.claude_tool("mcp__agentix__read", {}, 3, read)
        self.assertEqual([(p["seq"], p["agent"], p["title"], p["text"]) for p in shown["posts"]],
                         [(1, "lead", "排查", "Find it."), (2, "parser", "根因", "Pool is 4.")])
        spawned = runner.claude_tool("mcp__agentix__spawn", {"id": "parser", "brief": "b"}, 3,
                                     "The id parser was taken, so its id is parser-2. Started parser-2 on mac:~/w with claude-code/opus. Its brief is x#1. It is working on it now.")
        self.assertEqual(spawned["member"], "parser-2")

    def test_wake_posts_say_what_started_the_turn(self):
        text = ("New posts for you on the board, lead. Answer on the board with the post tool; your final message goes to the user, not to the board.\n\n"
                "## #6 检查 build 353\nFrom lead to lead, 2026-12-02 09:00\n\nlook at the review\n\n"
                "## jobs#9 tester 的回合失败\nFrom agentix to lead, 2026-12-02 09:31\n\ntester's turn failed and what it was given was not resent: timeout\n\n"
                "## jobs#10 done\nFrom tester to lead, tester, 2026-12-02 09:32\n\nok\n\n"
                "## app-bugs#3 App bug：输入框\nFrom agentix to lead, 2026-12-02 09:40\n\n输入框下沉\n\n"
                "## jobs#11 note\nFrom agentix to lead, 2026-12-02 09:41\n\nsomething else")
        items = runner.board_input({"id": "s2", "kind": "user", "text": text, "ts": 5, "ord": 8})
        self.assertEqual([(i["sender"], i.get("channel"), i.get("source"), i.get("about")) for i in items],
                         [("lead", None, "wake", None), ("agentix", "jobs", None, None), ("tester", "jobs", None, None),
                          ("agentix", "app-bugs", None, None), ("agentix", "jobs", None, None)])
        brief = runner.board_input({"id": "s0", "kind": "user", "text": text, "by": "brief"})
        self.assertEqual([i.get("brief") for i in brief], [True, None, None, None, None])

    def test_board_tools_are_drawn_as_the_swarm_tools(self):
        spawn = runner.claude_tool("mcp__agentix__spawn", {"name": "parser", "brief": "parse it"}, 3, "name: parser-2\nstate: idle")
        self.assertEqual((spawn["name"], spawn["member"], spawn["post"], spawn["done"]), ("swarm", "parser-2", "parse it", "Start @parser-2"))
        post = runner.claude_tool("mcp__agentix__post", {"text": "@lead done"}, 3, "seq: 9")
        self.assertEqual((post["name"], post["post"], post["done"]), ("post_message", "@lead done", "Post to @lead done"))
        # A post's title and a spawned agent's brief title are the one line the app shows.
        titled = runner.claude_tool("mcp__agentix__post", {"title": "解析完成", "text": "@lead done, see a.txt"}, 3, "seq: 10")
        self.assertEqual((titled["title"], titled["done"]), ("解析完成", "Post to @lead 解析完成"))
        spawned = runner.claude_tool("mcp__agentix__spawn", {"id": "lexer", "brief_title": "切分词法", "brief": "lex it"}, 3, "id: lexer\nstate: idle")
        self.assertEqual((spawned["member"], spawned["title"], spawned["post"]), ("lexer", "切分词法", "lex it"))
        read = runner.claude_tool("mcp__agentix__read", {}, 3, self.WAKE.split("\n", 1)[1])
        self.assertEqual((read["name"], [(p["seq"], p["agent"]) for p in read["posts"]]), ("read_board", [(17, "parser"), (18, "tester")]))
        self.assertEqual(runner.board_call("mcp_agentix_80ae67c1_wait", {"since": 17})[1:], ("swarm_wait", {"since": 17}))
        self.assertEqual(runner.board_call("call_mcp_tool", {"ServerName": "agentix_4a8bc82f", "ToolName": "agents", "Arguments": "{}"})[1], "swarm")
        self.assertIsNone(runner.board_call("mcp__things__things_overview", {}))
        progress = runner.claude_tool("mcp__agentix__progress", {"groups": [{"title": "ship it", "steps": []}]}, 3, "groups:")
        self.assertEqual((progress["name"], progress["done"]), ("swarm", "Update progress ship it"))
        seen = runner.claude_tool("mcp__agentix__read_conversation", {"agent": "parser"}, 3, "")
        self.assertEqual(seen["done"], "Read conversation @parser")
        # The board as a claude.ai connector is the same board.
        step = runner.claude_tool("mcp__claude_ai_agentix__progress_step", {"step": "ime", "status": "working"}, 3, "ok")
        self.assertEqual((step["name"], step["done"]), ("swarm", "Update progress"))

    def test_a_call_claude_code_refused_says_why(self):
        wrong = runner.claude_tool("mcp__claude_ai_tools__progress_step", {"step": "ime"}, 7,
                                   "<tool_use_error>Error: No such tool available: mcp__claude_ai_tools__progress_step</tool_use_error>")
        self.assertEqual((wrong["status"], wrong["detail"]), ("failed", "no such tool"))

    def test_a_claude_tool_call_is_found_in_its_transcript(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(runner, "CLAUDE_PROJECTS", d):
            os.makedirs(os.path.join(d, "-x"))
            with open(os.path.join(d, "-x", "11111111-2222-3333-4444-555555555555.jsonl"), "w") as f:
                f.write('{"type":"assistant","message":{"content":[{"type":"tool_use","id":"toolu_abc"}]}}\n')
            self.assertEqual(runner.claude_session_of("toolu_abc"), "11111111-2222-3333-4444-555555555555")
            self.assertIsNone(runner.claude_session_of("toolu_other"))
            # A conversation the scan has not taken in yet is still named by its transcript.
            store = runner.Store.__new__(runner.Store)
            store.sessions, store.board, store.claude = {}, {}, {}
            self.assertEqual(store.whose(tool_use_id="toolu_abc"),
                             {"session_id": "11111111-2222-3333-4444-555555555555", "engine": "claude-code", "agent": None})
            self.assertEqual(store.whose(tool_use_id="toolu_other"), {})

    def test_a_conversation_its_agent_moved_away_from_is_not_that_agent(self):
        # app-bugs#155: after a move to another engine, the old conversation's calls must not claim the agent.
        store = runner.Store.__new__(runner.Store)
        old = runner.Session("old-agy", "cli")
        store.sessions, store.claude = {"old-agy": old}, {}
        store.board, store.board_names = {"old-agy": "mover"}, {"mover": "new-claude"}
        store.agy_account_of = lambda sid: "antigravity"
        self.assertIsNone(store.whose(conversation_id="old-agy")["agent"])
        store.board_names = {"mover": "old-agy"}
        self.assertEqual(store.whose(conversation_id="old-agy")["agent"], "mover")
        with mock.patch.object(runner.Session, "archived", new_callable=mock.PropertyMock, return_value=True):
            self.assertIsNone(store.whose(conversation_id="old-agy")["agent"])

    def test_a_model_of_the_other_engine_is_refused(self):
        agy = runner.Session("agy-1", "cli")
        claude = runner.ClaudeSession("claude-1", "/tmp", account="claude-code", model="opus")
        with mock.patch.object(runner, "ACP") as acp:
            with self.assertRaises(ValueError):
                runner.STORE.set_model(agy, "opus", engine="claude-code")
            with self.assertRaises(ValueError):
                runner.STORE.set_model(claude, "gemini-4-neon-medium", engine="antigravity-2")
            acp.call.assert_not_called()
        self.assertEqual(claude.model, "opus")

    def test_a_board_call_shows_the_arguments_the_agent_gave(self):
        self.assertEqual(runner.board_args("mcp_agentix_b9e40f5a_agents", {"channel": "/", "toolSummary": "x"}), ("agents", {"channel": "/"}))
        self.assertEqual(runner.board_args("call_mcp_tool", {"ServerName": "agentix_1", "ToolName": "agents", "Arguments": '{"channel": "/"}'}),
                         ("agents", {"channel": "/"}))
        seen = runner.claude_tool("mcp__agentix__agents", {"channel": "/"}, 3, "agents: {}")
        self.assertEqual((seen["name"], json.loads(seen["args"])), ("swarm", {"channel": "/"}))

    def test_an_at_name_of_a_group_member_links_to_its_conversation(self):
        with mock.patch.object(runner.STORE, "board_names", {"parser": "c-1"}):
            text = runner.board_links("@parser is done, @nobody is not; see [parser](conversation://parser), a@parser, `@parser`")
        self.assertEqual(text, "[parser](conversation://c-1) is done, @nobody is not; see [parser](conversation://c-1), a@parser, `@parser`")

    def test_any_agent_named_with_an_at_links_under_its_display_name(self):
        with mock.patch.object(runner.STORE, "board_names", {}), mock.patch.object(runner.STORE, "board_labels", {}), \
                mock.patch.object(runner.STORE, "board", {}), mock.patch.object(runner, "_atomic_write_json"):
            runner.STORE.board_directory({"agents": {"kenil": {"session": "c-9", "label": "Infra"}, "rukut": {"session": "c-3"}}})
            text = runner.board_links("ask @kenil and @rukut")
        self.assertEqual(text, "ask [Infra](conversation://c-9) and [rukut](conversation://c-3)")

    def test_a_notification_names_agents_by_their_names(self):
        with mock.patch.object(runner.STORE, "board_names", {"kenil": "c-9"}), mock.patch.object(runner.STORE, "board_labels", {"kenil": "Infra"}):
            self.assertEqual(runner.clean_notification_text("ask @kenil, also `@kenil`, not `@types/node` or `ask @kenil`"), "ask Infra, also Infra, not @types/node or ask @kenil")

    def test_an_agent_written_as_code_stays_literal(self):
        with mock.patch.object(runner.STORE, "board_names", {"work": "c-7"}), mock.patch.object(runner.STORE, "board_labels", {}):
            text = runner.board_links("回帖 @work，`@work` 和 `ask @work` 不动\n```\n@work\n```")
        self.assertEqual(text, "回帖 [work](conversation://c-7)，`@work` 和 `ask @work` 不动\n```\n@work\n```")

    def test_an_at_id_right_after_chinese_names_its_agent(self):
        """Chinese runs straight into a mention; a word character before an @id is ASCII, never 了 (app-bugs#114)."""
        names = {"channel-user-design": "c-5", "c": "c-1", "2fa": "c-2"}
        with mock.patch.object(runner.STORE, "board_names", names), mock.patch.object(runner.STORE, "board_labels", {}):
            text = runner.board_links("已经开了@channel-user-design（用 Claude），也问了@c 和 @2fa，x@c 不动")
        self.assertEqual(text, "已经开了[channel-user-design](conversation://c-5)（用 Claude），"
                               "也问了[c](conversation://c-1) 和 [2fa](conversation://c-2)，x@c 不动")


class MentionsInTranscriptTest(_SwarmdHTTPTestBase):
    def test_a_reply_keeps_the_at_id_the_agent_wrote(self):
        """app-bugs#114: the runner used to write the conversation of the moment into the text, which froze a
        dead id into every older message: after the agent moved to another engine the app drew those as gray
        discs opening a retired conversation. The app resolves the @id when it draws instead."""
        t0 = int(time.time())
        sid = "cccccccc-1111-4000-8000-000000000114"
        text = "已经开了 @channel-user-design （用 Claude），写出方案后直接发在 @channel-user-design 里和你讨论。"
        s = self._create_cli_session(sid, [
            (0, 14, 3, _make_user_step("开一个频道与订阅设计", ts=t0 - 30)),
            (1, 15, 3, _make_planner_step(answer=text, ts=t0 - 20)),
        ])
        s.read_db()
        with mock.patch.object(runner.STORE, "board_names", {"channel-user-design": "conv-retired"}), \
                mock.patch.object(runner.STORE, "board_labels", {"channel-user-design": "频道与订阅设计"}):
            items = s.items()
            agent = [it["text"] for it in items if it.get("kind") == "agent"]
            # What the stream diffs against is what the transcript shows: no read-time rewrite to miss.
            fresh = {it["id"]: json.dumps(runner.slim_item(it), ensure_ascii=False, sort_keys=True)
                     for it in items if not it.get("live")}
        self.assertEqual(agent, [text])
        self.assertNotIn("conversation://", "".join(agent))
        self.assertEqual({k: v for k, v in s.db_slim_snap.items() if k in fresh}, fresh)
        # The push notification still reads as the agent's name, not its id.
        with mock.patch.object(runner.STORE, "board_names", {"channel-user-design": "conv-new"}), \
                mock.patch.object(runner.STORE, "board_labels", {"channel-user-design": "频道与订阅设计"}):
            body = runner.clean_notification_text(text)
        self.assertIn("频道与订阅设计", body)
        self.assertNotIn("@channel-user-design", body)


class SidebarListTest(_SwarmdHTTPTestBase):
    def test_a_board_group_from_the_hub_shows_as_the_leads_swarm(self):
        t0 = int(time.time())
        lead, worker = "board-lead-1", "board-worker-1"
        for sid in (lead, worker):
            self._create_cli_session(sid, [(0, 14, 3, _make_user_step(sid, ts=t0 - 30))]).read_db()
        group = {"session": lead, "title": "Ship", "model": "m",
                 "members": [{"name": "parser", "display_name": "Parser", "brief_title": "解析输入", "session": worker, "model": "m"}],
                 "posts": [{"seq": 4, "agent": "coordinator", "title": "解析输入", "text": "@parser parse it", "time": "2026-11-29T06:00:00.000Z"}]}
        self.assertEqual(self.request("POST", "/v1/board", body=group)[0], 200)
        detail = runner.STORE.swarm_detail(lead)
        self.assertEqual([(m["name"], m["conversation"], m["display_name"], m["brief_title"]) for m in detail["members"]],
                         [("parser", worker, "Parser", "解析输入")])
        self.assertEqual(runner.STORE.sessions[worker].title, "Parser")  # its board name, as the app's Member.label
        self.assertEqual(detail["board"][0]["title"], "解析输入")
        self.assertEqual(detail["board"][0]["text"], "@parser parse it")
        self.assertNotIn("plan", detail)
        self.assertNotIn(worker, [x["id"] for x in json.loads(self.request("GET", "/v1/sessions")[2])["sessions"]])
        progress = {"updated": t0, "groups": [{"title": "Ship", "steps": [{"id": "1", "title": "Parse", "status": "working", "involved": ["parser"],
                                                                        "count": {"current": 3, "total": 10, "unit": "files"}, "updated": t0}]}]}
        self.assertEqual(self.request("POST", "/v1/progress", body={"session": lead, "progress": progress})[0], 200)
        self.assertEqual(runner.STORE.swarm_detail(lead)["progress"], progress)
        self.assertEqual(json.loads(self.request("GET", "/v1/sessions/%s" % lead)[2])["session"]["progress"], progress)
        # Groups persisted in groups.json reload directly into memory on restart without disk scanning.
        restarted = runner.Store()
        restarted._load_groups()  # as the runner does once STORE exists
        self.assertIn(lead, restarted.swarms)
        self.assertEqual(restarted.swarm_of.get(worker), lead)
        self.assertEqual(restarted.swarms[lead]["board"][0]["text"], "@parser parse it")

    def test_pinned_chats_keep_pin_order_when_messages_arrive(self):
        t0 = int(time.time())
        a, b, c = "pin-a", "pin-b", "pin-c"
        for i, sid in enumerate((a, b, c)):
            self._create_cli_session(sid, [(0, 14, 3, _make_user_step(sid, ts=t0 - 300 + i))]).read_db()
        runner.STORE.scan()
        self.assertEqual(self.request("POST", f"/v1/sessions/{a}/organize", body={"pinned": 1795000001.0})[0], 200)
        self.assertEqual(self.request("POST", f"/v1/sessions/{b}/organize", body={"pinned": 1795000002.0})[0], 200)

        def order():
            return [x["id"] for x in json.loads(self.request("GET", "/v1/sessions")[2])["sessions"]]

        self.assertEqual(order()[:3], [a, b, c])
        # A newer message in the second pinned chat does not lift it over the first.
        self._create_cli_session(b, [(0, 14, 3, _make_user_step(b, ts=t0 - 300)),
                                     (1, 14, 3, _make_user_step("again", ts=t0))]).read_db()
        runner.STORE.scan()
        self.assertEqual(order()[:3], [a, b, c])
        self.assertEqual(self.request("POST", f"/v1/sessions/{a}/organize", body={"pinned": False})[0], 200)
        self.assertEqual(order()[:1], [b])

        # A pin an older app sent as `true` gets a time once, keeping the place it had, and keeps it after.
        self.assertEqual(self.request("POST", f"/v1/sessions/{c}/organize", body={"pinned": True})[0], 200)
        self.assertEqual(order()[:2], [c, b])
        self.assertEqual(runner.STORE.org["sessions"][c]["pinned"], 1.0)
        # Pinning again (an agent's update) keeps its place in pin order.
        self.assertEqual(self.request("POST", f"/v1/sessions/{c}/organize", body={"pinned": 1795000009.0})[0], 200)
        self.assertEqual(runner.STORE.org["sessions"][c]["pinned"], 1.0)
        self._create_cli_session(a, [(0, 14, 3, _make_user_step(a, ts=t0 - 300)),
                                     (1, 14, 3, _make_user_step("later", ts=t0 + 5))]).read_db()
        runner.STORE.scan()
        self.assertEqual(order()[:3], [c, b, a])

    def test_archived_list_and_worker_rename(self):
        t0 = int(time.time())
        coord, worker, old = "side-coord-1", "side-worker-1", "side-old-1"
        for sid in (coord, worker, old):
            self._create_cli_session(sid, [(0, 14, 3, _make_user_step(sid, ts=t0 - 30))]).read_db()
        runner.STORE.show_group({"session": coord, "title": "S", "members": [{"name": "worker-1", "session": worker}]})

        self.assertEqual(self.request("POST", f"/v1/sessions/{old}/organize", body={"archived": True})[0], 200)
        code, _, raw = self.request("GET", "/v1/sessions")
        self.assertEqual(code, 200)
        listing = json.loads(raw)
        self.assertNotIn(old, [x["id"] for x in listing["sessions"]])
        self.assertEqual([x["id"] for x in listing["archived"]], [old])

        self.assertEqual(self.request("POST", f"/v1/sessions/{worker}/organize", body={"title": "Planner"})[0], 200)
        member = runner.STORE.swarm_detail(coord)["members"][0]
        self.assertEqual((member["name"], member["title"]), ("worker-1", "Planner"))
        self.assertEqual(runner.STORE.get(worker).title, "Planner")

        # A pinned worker is listed under its coordinator for every device, newest pin last.
        self.assertEqual(self.request("POST", f"/v1/sessions/{worker}/organize", body={"pinned": 1795000000.5})[0], 200)
        listing = json.loads(self.request("GET", "/v1/sessions")[2])
        row = next(x for x in listing["sessions"] if x["id"] == coord)
        self.assertEqual(row["pinned_workers"], [{"id": worker, "name": "Planner", "unread_at": 0.0, "read_at": row["pinned_workers"][0]["read_at"], "asking": False}])
        self.assertEqual(self.request("POST", f"/v1/sessions/{worker}/organize", body={"pinned": False})[0], 200)
        listing = json.loads(self.request("GET", "/v1/sessions")[2])
        self.assertEqual(next(x for x in listing["sessions"] if x["id"] == coord)["pinned_workers"], [])

    def test_asking_workers_listed_on_coordinator_row(self):
        """An unpinned worker waiting on a question is named on its coordinator's row (`asking_workers`) and in the
        list's `asking` (what swarmd adds to a coordinator on another machine), apart from `pinned_workers`."""
        t0 = int(time.time())
        coord, worker, pinned, other = "ask-coord-1", "ask-worker-1", "ask-pinned-1", "ask-other-1"
        for sid in (coord, worker, pinned, other):
            self._create_cli_session(sid, [(0, 14, 3, _make_user_step(sid, ts=t0 - 30))]).read_db()
        runner.STORE.show_group({"session": coord, "title": "S", "members": [
            {"name": "floor-gap", "session": worker}, {"name": "pinned-one", "session": pinned}]})
        self.assertEqual(self.request("POST", f"/v1/sessions/{pinned}/organize", body={"pinned": 1795000000.5})[0], 200)
        # A worker whose coordinator lives on another machine: known only through its spawn.
        with runner.STORE.lock:
            runner.STORE._register_spawned_worker_locked(other, agent="remote-ask", swarm="ask-remote-coord", worker=True)

        def listing():
            return json.loads(self.request("GET", "/v1/sessions")[2])

        def row(lst):
            return next(x for x in lst["sessions"] if x["id"] == coord)

        lst = listing()
        self.assertEqual(row(lst)["asking_workers"], [])
        self.assertFalse(row(lst)["waiting_on_you"])
        self.assertEqual(lst["asking"], [])

        q = {"id": "q1", "questions": [{"key": "a", "question": "?"}]}
        for sid in (worker, pinned, other):
            runner.STORE.sessions[sid].question = dict(q)
        lst = listing()
        self.assertEqual(sorted(w["id"] for w in row(lst)["asking_workers"]), sorted([worker, pinned]))
        self.assertTrue(row(lst)["waiting_on_you"])
        # Asking never pins: only the pinned worker is in pinned_workers.
        self.assertEqual([w["id"] for w in row(lst)["pinned_workers"]], [pinned])
        self.assertNotIn(worker, runner.STORE.org["sessions"].get(worker, {}).get("pinned", "") or "")
        self.assertEqual(sorted((a["id"], a["swarm"]) for a in lst["asking"]),
                         sorted([(worker, coord), (pinned, coord), (other, "ask-remote-coord")]))

        # Answered (or archived): gone from both at once.
        runner.STORE.sessions[worker].question = None
        self.assertEqual(self.request("POST", f"/v1/sessions/{pinned}/organize", body={"archived": True})[0], 200)
        lst = listing()
        self.assertEqual(row(lst)["asking_workers"], [])
        self.assertFalse(row(lst)["waiting_on_you"])
        self.assertEqual([a["id"] for a in lst["asking"]], [other])

    def test_archive_clears_pin_and_blocks_pinning(self):
        t0 = int(time.time())
        coord, worker, top, pbtxt_top = "ap-coord-1", "ap-worker-1", "ap-top-1", "ap-pbtxt-1"
        for sid in (coord, worker, top, pbtxt_top):
            self._create_cli_session(sid, [(0, 14, 3, _make_user_step(sid, ts=t0 - 30))]).read_db()
        runner.STORE.show_group({"session": coord, "title": "S", "members": [{"name": "w", "session": worker}]})
        # Simulate an agy annotation that has both archived: true and pinned: true on disk.
        ann_dir = os.path.join(self.cli_dir, "annotations")
        os.makedirs(ann_dir, exist_ok=True)
        with open(os.path.join(ann_dir, f"{pbtxt_top}.pbtxt"), "w") as f:
            f.write("archived: true\npinned: true\n")
        runner.STORE.catalog()
        runner.STORE.scan()

        # Legacy agy archived+pinned is cleaned on scan and stays unpinned after unarchive.
        listing = json.loads(self.request("GET", "/v1/sessions")[2])
        pb_row = next(x for x in listing["archived"] if x["id"] == pbtxt_top)
        self.assertFalse(pb_row["pinned"])
        self.assertEqual(self.request("POST", f"/v1/sessions/{pbtxt_top}/organize", body={"archived": False})[0], 200)
        listing = json.loads(self.request("GET", "/v1/sessions")[2])
        pb_row = next(x for x in listing["sessions"] if x["id"] == pbtxt_top)
        self.assertFalse(pb_row["pinned"])

        # Archiving a pinned top-level chat unpins it; pinning while archived is ignored; unarchiving does not re-pin.
        self.assertEqual(self.request("POST", f"/v1/sessions/{top}/organize", body={"pinned": 1795000001.0})[0], 200)
        self.assertEqual(self.request("POST", f"/v1/sessions/{top}/organize", body={"archived": True})[0], 200)
        listing = json.loads(self.request("GET", "/v1/sessions")[2])
        self.assertFalse(next(x for x in listing["archived"] if x["id"] == top)["pinned"])
        self.assertNotIn("pinned", runner.STORE.org["sessions"].get(top, {}))
        self.assertEqual(self.request("POST", f"/v1/sessions/{top}/organize", body={"pinned": 1795000009.0})[0], 200)
        self.assertNotIn("pinned", runner.STORE.org["sessions"].get(top, {}))
        self.assertEqual(self.request("POST", f"/v1/sessions/{top}/organize", body={"archived": False})[0], 200)
        listing = json.loads(self.request("GET", "/v1/sessions")[2])
        self.assertFalse(next(x for x in listing["sessions"] if x["id"] == top)["pinned"])

        # Archiving a pinned worker clears its pin and removes it from pinned_workers; unarchiving does not re-pin.
        self.assertEqual(self.request("POST", f"/v1/sessions/{worker}/organize", body={"pinned": 1795000002.0})[0], 200)
        listing = json.loads(self.request("GET", "/v1/sessions")[2])
        self.assertEqual([w["id"] for w in next(x for x in listing["sessions"] if x["id"] == coord)["pinned_workers"]], [worker])
        self.assertEqual(self.request("POST", f"/v1/sessions/{worker}/organize", body={"archived": True})[0], 200)
        listing = json.loads(self.request("GET", "/v1/sessions")[2])
        self.assertEqual(next(x for x in listing["sessions"] if x["id"] == coord)["pinned_workers"], [])
        self.assertEqual(self.request("POST", f"/v1/sessions/{worker}/organize", body={"pinned": 1795000009.0})[0], 200)
        self.assertNotIn("pinned", runner.STORE.org["sessions"].get(worker, {}))
        self.assertEqual(self.request("POST", f"/v1/sessions/{worker}/organize", body={"archived": False})[0], 200)
        listing = json.loads(self.request("GET", "/v1/sessions")[2])
        self.assertEqual(next(x for x in listing["sessions"] if x["id"] == coord)["pinned_workers"], [])

    def test_archive_while_busy_defers_until_turn_ends(self):
        t0 = int(time.time())
        sid = "defer-top-1"
        s = self._create_cli_session(sid, [(0, 14, 3, _make_user_step("hi", ts=t0 - 120)),
                                           (1, 15, 3, _make_planner_step(answer="done", ts=t0 - 110))])
        s.read_db()
        runner.STORE.scan()
        self.assertEqual(self.request("POST", f"/v1/sessions/{sid}/organize", body={"pinned": 1795000001.0})[0], 200)
        # Simulate an active turn: archiving defers without unpinning or cancelling.
        s.turn = True
        code, _, raw = self.request("POST", f"/v1/sessions/{sid}/organize", body={"archived": True, "pinned": False})
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(raw).get("archive_pending"))
        self.assertFalse(s.archived)
        self.assertIn(sid, runner.STORE.archive_pending)
        self.assertTrue(runner.STORE.org["sessions"][sid].get("pinned"))
        # Flush while still busy keeps it active.
        runner.STORE.flush_pending_archives()
        self.assertFalse(s.archived)
        # Explicit unarchive cancels pending archive.
        self.assertEqual(self.request("POST", f"/v1/sessions/{sid}/organize", body={"archived": False})[0], 200)
        self.assertNotIn(sid, runner.STORE.archive_pending)
        # Sending a new message while pending archive also cancels it.
        self.assertEqual(self.request("POST", f"/v1/sessions/{sid}/organize", body={"archived": True, "pinned": False})[0], 200)
        self.assertIn(sid, runner.STORE.archive_pending)
        self.assertEqual(self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "wait, one more"})[0], 202)
        self.assertNotIn(sid, runner.STORE.archive_pending)
        s.pending.clear()
        s.queue.clear()
        # Re-request archive while busy; once turn ends, flush archives and unpins it.
        s.turn = True
        self.assertEqual(self.request("POST", f"/v1/sessions/{sid}/organize", body={"archived": True, "pinned": False})[0], 200)
        s.turn = False
        runner.STORE.flush_pending_archives()
        self.assertTrue(s.archived)
        self.assertNotIn("pinned", runner.STORE.org["sessions"].get(sid, {}))
        self.assertNotIn(sid, runner.STORE.archive_pending)


class SubagentMemberTest(_SwarmdHTTPTestBase):
    def test_subagents_are_named_by_role_not_type(self):
        """agy's invoke_subagent children all have agent_name `self` or `research`; the map and the
        senders of their reports use the role the parent gave each one, and equal roles stay apart."""
        t0 = int(time.time())
        lead, kids = "sub-lead", ["sub-a", "sub-b", "sub-c"]
        for sid in [lead] + kids:
            self._create_cli_session(sid, [(0, 14, 3, _make_user_step(sid, ts=t0 - 30))]).read_db()
        roles = {"sub-a": "Backend Perf Engineer", "sub-b": "WebView Perf Engineer", "sub-c": "WebView Perf Engineer"}
        con = sqlite3.connect(os.path.join(self.cli_dir, "conversation_summaries.db"))
        con.execute("create table conversation_summaries (conversation_id text primary key, title text, workspace_uris text,"
                    " agent_name text, parent_conversation_id text, step_count integer, app_data_dir text, raw_summary blob)")
        for sid in kids:
            raw = _pb_bytes(17, _pb_bytes(8, _pb_bytes(1, "self") + _pb_bytes(2, roles[sid])))
            con.execute("insert into conversation_summaries values (?, '', '[]', 'self', ?, 1, '', ?)", (sid, lead, raw))
        con.commit()
        con.close()
        runner.STORE.catalog()
        for sid in kids:
            runner.STORE.get(sid).turn = True
        members = runner.STORE.swarm_detail(lead)["members"]
        names = sorted(m["name"] for m in members)
        self.assertEqual(names, ["Backend Perf Engineer", "WebView Perf Engineer", "WebView Perf Engineer 2"])
        self.assertEqual({(m["kind"], m["parent"]) for m in members}, {("subagent", "coordinator")})
        self.assertEqual(runner.STORE.get("sub-a").title, "Backend Perf Engineer")
        sub = runner.STORE.get("sub-a")
        self.assertTrue(sub.summary()["subagent"])
        self.assertFalse(sub.state()["can_send"])
        self.assertFalse(runner.STORE.get(lead).summary()["subagent"])

    def test_a_finished_subagent_leaves_the_members(self):
        """A subagent belongs to its parent's tool call: once that call is over it is no member at all."""
        t0 = int(time.time())
        lead, kid = "fin-lead", "fin-kid"
        self._create_cli_session(lead, [(0, 14, 3, _make_user_step(lead, ts=t0 - 3600))]).read_db()
        self._create_cli_session(kid, [(0, 14, 3, _make_user_step(kid, ts=t0 - 3600)),
                                       (1, 15, 3, _make_planner_step(answer="done", ts=t0 - 3500))]).read_db()
        con = sqlite3.connect(os.path.join(self.cli_dir, "conversation_summaries.db"))
        con.execute("create table conversation_summaries (conversation_id text primary key, title text, workspace_uris text,"
                    " agent_name text, parent_conversation_id text, step_count integer, app_data_dir text, raw_summary blob)")
        con.execute("insert into conversation_summaries values (?, 'Checker', '[]', 'self', ?, 1, '', NULL)", (kid, lead))
        con.commit()
        con.close()
        runner.STORE.catalog()
        self.assertEqual(runner.STORE.swarm_detail(lead)["members"], [])
        self.assertEqual(runner.STORE.swarm_counts(lead), (0, 0))
        self.assertEqual(runner.STORE.pinned_workers(lead), [])


class PendingWakeTest(_SwarmdHTTPTestBase):
    def test_a_wake_sent_from_here_shows_as_messages_from_the_senders(self):
        s = self._create_cli_session("lead-1", [(0, 14, 3, _make_user_step(text="start"))])
        s.pending.append({"id": "live7", "ord": 2050000007, "kind": "user", "text": BoardAgentShapesTest.WAKE,
                          "ts": runner.now(), "live": True, "base": s.user_steps})
        s.turn = True
        got = [(i["id"], i["kind"], i.get("sender")) for i in s.items() if i["id"].startswith("live7")]
        self.assertEqual(got, [("live7", "inbox", "parser"), ("live7p1", "inbox", "tester")])


class DefaultModelTest(_SwarmdHTTPTestBase):
    def _new(self, model):
        calls = []

        def call(method, params, timeout=None, account=None):
            calls.append((method, params))
            if method == "session/new":
                return {"sessionId": "fresh-%d" % len(calls), "models": {
                    "availableModels": [{"modelId": "m-high", "name": "M (High)"}, {"modelId": "m-medium", "name": "M (Medium)"}],
                    "currentModelId": "m-high"}}
            return {}

        runner.ACP.call = call
        runner.STORE.default_model = "m-medium"
        s = runner.STORE.new_session("", None, model)
        return s, [p["modelId"] for m, p in calls if m == "session/set_model"]

    def test_new_session_without_model_uses_default(self):
        s, set_to = self._new(None)
        self.assertEqual(set_to, ["m-medium"])
        self.assertEqual(s.model, "m-medium")

    def test_missing_folder_is_refused_before_agy(self):
        calls = []
        runner.ACP.call = lambda method, params, timeout=None, account=None: calls.append(method) or {}
        with self.assertRaises(ValueError):
            runner.STORE.new_session("hi", "/nonexistent-folder-for-test")
        self.assertEqual(calls, [])

    def test_explicit_model_wins(self):
        s, set_to = self._new("m-high")
        self.assertEqual(set_to, [])
        self.assertEqual(s.model, "m-high")


class ClaudeBypassTest(_SwarmdHTTPTestBase):
    def test_new_claude_session_starts_in_bypass(self):
        calls = []

        class Pool:
            def call(self, method, params, timeout=None):
                calls.append((method, params))
                return {"sessionId": "cc-new"} if method == "session/new" else {}

        orig = runner.CLAUDE.get
        runner.CLAUDE.get = lambda account=None: Pool()
        try:
            runner.STORE.new_claude_session("", runner.HOME, agent="probe")
        finally:
            runner.CLAUDE.get = orig
        new = [p for m, p in calls if m == "session/new"]
        # bypassPermissions comes first; the default model and effort follow it (claude_config_options).
        self.assertEqual(new[0]["configOptions"][0], {"configId": "mode", "value": "bypassPermissions"})
        self.assertEqual(new[0]["configOptions"],
                         runner.claude_config_options(runner.STORE.claude_default))


class SwarmdMediaTest(_SwarmdHTTPTestBase):
    def test_cli_media_decode_and_serve_and_fallback(self):
        sid = "cli-sess-1"
        png_disk = _make_png((10, 200, 30))
        png_inline = _make_png((255, 0, 0))
        upload_dir = os.path.join(self.cli_dir, "brain", sid, ".user_uploaded")
        os.makedirs(upload_dir, exist_ok=True)
        disk_file = os.path.join(upload_dir, "uploaded_media_1795220138589.png")
        with open(disk_file, "wb") as f:
            f.write(png_disk)

        payload = _make_user_step(
            text="What colour is the attached image?",
            medias=[{"mime": "image/png", "inline": png_inline, "path": disk_file}],
        )
        self._create_cli_session(sid, [(6, 14, 3, payload)])

        code, _, raw = self.request("GET", f"/v1/sessions/{sid}")
        self.assertEqual(code, 200)
        doc = json.loads(raw)
        items = doc["session"]["items"]
        self.assertEqual(len(items), 1)
        it = items[0]
        self.assertEqual(it["id"], "s6")
        self.assertEqual(it["text"], "What colour is the attached image?")
        self.assertEqual(it["attachments"], ["uploaded_media_1795220138589.png"])
        self.assertEqual(
            it["media"],
            [
                {
                    "id": "s6-0",
                    "name": "uploaded_media_1795220138589.png",
                    "mime": "image/png",
                    "url": f"/v1/sessions/{sid}/media/s6/0",
                    "thumbUrl": f"/v1/sessions/{sid}/media/s6/0?thumb=1",
                    "key": it["media"][0]["key"],
                    "w": 4,
                    "h": 4,
                }
            ],
        )

        # Prefers disk file f5
        code, hdrs, data = self.request("GET", f"/v1/sessions/{sid}/media/s6/0")
        self.assertEqual(code, 200)
        self.assertEqual(data, png_disk)
        self.assertEqual(hdrs.get("Content-Type"), "image/png")
        self.assertIn("immutable", hdrs.get("Cache-Control", ""))
        self.assertNotIn("Content-Encoding", hdrs)

        # Numeric step without "s" prefix also accepted
        code, _, data = self.request("GET", f"/v1/sessions/{sid}/media/6/0")
        self.assertEqual(code, 200)
        self.assertEqual(data, png_disk)

        # Remove disk file -> falls back to inline f2
        os.remove(disk_file)
        code, hdrs, data = self.request("GET", f"/v1/sessions/{sid}/media/s6/0")
        self.assertEqual(code, 200)
        self.assertEqual(data, png_inline)
        self.assertEqual(hdrs.get("Content-Type"), "image/png")

    def test_cli_media_decode_and_thumb_magic_mime(self):
        sid = "cli-media-1"
        png_disk = _make_png((0, 0, 255))
        jpeg_thumb = _make_jpeg_bytes()
        upload_dir = os.path.join(self.cli_dir, "brain", sid, ".user_uploaded")
        os.makedirs(upload_dir, exist_ok=True)
        disk_file = os.path.join(upload_dir, "media_1795224199224_ad8dcde0.png")
        with open(disk_file, "wb") as f:
            f.write(png_disk)

        payload = _make_user_step(
            text="check screenshot",
            medias=[
                {
                    "mime": "image/png",
                    "inline": b"",
                    "name": "image.png",
                    "path": disk_file,
                    "thumb": jpeg_thumb,
                }
            ],
        )
        self._create_cli_session(sid, [(461, 14, 3, payload)])

        code, _, raw = self.request("GET", f"/v1/sessions/{sid}")
        self.assertEqual(code, 200)
        it = json.loads(raw)["session"]["items"][0]
        self.assertEqual(it["media"][0]["name"], "image.png")
        self.assertEqual(it["media"][0]["mime"], "image/png")
        self.assertEqual(it["attachments"], ["image.png"])

        # Original returns full PNG from f5
        code, hdrs, data = self.request("GET", f"/v1/sessions/{sid}/media/s461/0")
        self.assertEqual(code, 200)
        self.assertEqual(data, png_disk)
        self.assertEqual(hdrs.get("Content-Type"), "image/png")

        # ?thumb=1 returns f6 JPEG with sniffed image/jpeg Content-Type (NOT f1 image/png!)
        code, hdrs, data = self.request("GET", f"/v1/sessions/{sid}/media/s461/0?thumb=1")
        self.assertEqual(code, 200)
        self.assertEqual(data, jpeg_thumb)
        self.assertEqual(hdrs.get("Content-Type"), "image/jpeg")
        self.assertNotIn("Content-Encoding", hdrs)

        # If f5 disappears and f2 is empty, non-thumb falls back to f6 with sniffed image/jpeg
        os.remove(disk_file)
        code, hdrs, data = self.request("GET", f"/v1/sessions/{sid}/media/s461/0")
        self.assertEqual(code, 200)
        self.assertEqual(data, jpeg_thumb)
        self.assertEqual(hdrs.get("Content-Type"), "image/jpeg")

    def test_image_only_message_retained_with_title_and_preview_fallback(self):
        sid_one = "img-only-1"
        sid_two = "img-only-2"
        png = _make_png((255, 128, 0))
        webp = _make_webp_bytes()

        self._create_cli_session(
            sid_one,
            [(0, 14, 3, _make_user_step(text="", medias=[{"mime": "image/png", "inline": png}]))],
        )
        self._create_cli_session(
            sid_two,
            [
                (
                    0,
                    14,
                    3,
                    _make_user_step(
                        text="",
                        medias=[
                            {"mime": "image/png", "inline": png},
                            {"mime": "image/webp", "inline": webp},
                        ],
                    ),
                )
            ],
        )

        code, _, raw = self.request("GET", f"/v1/sessions/{sid_one}")
        self.assertEqual(code, 200)
        s1 = json.loads(raw)["session"]
        self.assertEqual(len(s1["items"]), 1)
        self.assertEqual(s1["items"][0]["text"], "")
        self.assertEqual(s1["items"][0]["media"][0]["name"], "image-1.png")
        self.assertEqual(s1["title"], "Image")
        self.assertEqual(s1["preview"], "Image")

        code, _, raw = self.request("GET", f"/v1/sessions/{sid_two}")
        self.assertEqual(code, 200)
        s2 = json.loads(raw)["session"]
        self.assertEqual(len(s2["items"]), 1)
        self.assertEqual(len(s2["items"][0]["media"]), 2)
        self.assertEqual(s2["items"][0]["media"][1]["name"], "image-2.webp")
        self.assertEqual(s2["title"], "2 images")
        self.assertEqual(s2["preview"], "2 images")

        listed_ids = [x["id"] for x in runner.STORE.list()]
        self.assertIn(sid_one, listed_ids)
        self.assertIn(sid_two, listed_ids)

    def test_send_same_second_duplicate_names_uploads_and_db_handoff(self):
        sid = "cli-live-1"
        s = self._create_cli_session(sid, [])
        s.loaded = True
        s.turn = True  # keep queued so we can inspect pending live<N> before _prompt runs

        png1 = _make_png((255, 0, 0))
        png2 = _make_png((0, 255, 0))
        txt = b"hello attachment"
        runner.now = lambda: 1795229999.12

        body = {
            "text": "",
            "attachments": [
                {"name": "image.png", "mime": "image/png", "data": base64.b64encode(png1).decode()},
                {"name": "image.png", "mime": "image/png", "data": base64.b64encode(png2).decode()},
                {"name": "../notes.txt", "mime": "text/plain", "data": base64.b64encode(txt).decode()},
            ],
        }
        code, _, raw = self.request("POST", f"/v1/sessions/{sid}/messages", body=body)
        self.assertEqual(code, 202)
        item = json.loads(raw)["item"]
        self.assertTrue(item["id"].startswith("live"))
        self.assertEqual(item["attachments"], ["image.png", "image.png", "notes.txt"])
        self.assertEqual(len(item["media"]), 2)
        self.assertEqual(item["media"][0]["id"], f"{item['id']}-0")
        self.assertEqual(item["media"][1]["id"], f"{item['id']}-1")
        self.assertNotEqual(item["media"][0]["url"], item["media"][1]["url"])
        self.assertEqual(item["media"][0]["url"], item["media"][0]["thumbUrl"])

        # Both distinct images served via /uploads/ without overwriting each other
        c1, h1, d1 = self.request("GET", item["media"][0]["url"])
        c2, h2, d2 = self.request("GET", item["media"][1]["url"])
        self.assertEqual((c1, d1, h1.get("Content-Type")), (200, png1, "image/png"))
        self.assertEqual((c2, d2, h2.get("Content-Type")), (200, png2, "image/png"))
        self.assertIn("immutable", h1.get("Cache-Control", ""))
        self.assertNotIn("Content-Encoding", h1)

        # Prompt has the sent-at line, 2 ACP image blocks + 1 text block for non-image file
        prompt = s.sent[item["id"]]
        self.assertTrue(prompt[0]["text"].startswith("<sent-at>"))
        prompt = prompt[1:]
        self.assertEqual(len(prompt), 3)
        self.assertEqual(prompt[0]["type"], "image")
        self.assertEqual(prompt[1]["type"], "image")
        self.assertEqual(prompt[2]["type"], "text")
        self.assertIn("附件 notes.txt 已保存在", prompt[2]["text"])

        # Simulate _prompt dispatching the queued item and agy writing step_type=14 into .db
        # -> live item drops and s0 takes over seamlessly
        for q in s.queue:
            q.pop("queued", None)
        s.queue.clear()
        db_payload = _make_user_step(
            text="",
            medias=[
                {"mime": "image/png", "inline": png1, "name": "image.png"},
                {"mime": "image/png", "inline": png2, "name": "image.png"},
            ],
        )
        _write_db(s.db_path, [(0, 14, 3, db_payload)])
        s.db_stamp = None
        s.turn = False
        code, _, raw = self.request("GET", f"/v1/sessions/{sid}")
        self.assertEqual(code, 200)
        items = json.loads(raw)["session"]["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], "s0")
        self.assertEqual(items[0]["media"][0]["url"], f"/v1/sessions/{sid}/media/s0/0")
        self.assertEqual(items[0]["media"][1]["url"], f"/v1/sessions/{sid}/media/s0/1")

    def test_security_path_traversal_bad_base64_and_body_too_large(self):
        sid = "cli-sec-1"
        s = self._create_cli_session(sid, [])
        s.loaded = True

        secret_file = os.path.join(self.root, "secret.txt")
        with open(secret_file, "wb") as f:
            f.write(b"top-secret")

        # 1) f5 outside brain/<sid>/.user_uploaded (direct path & symlink) must be rejected
        upload_dir = os.path.join(self.cli_dir, "brain", sid, ".user_uploaded")
        os.makedirs(upload_dir, exist_ok=True)
        link_path = os.path.join(upload_dir, "escape.png")
        os.symlink(secret_file, link_path)

        payload_outside = _make_user_step(text="x", medias=[{"mime": "image/png", "path": secret_file}])
        payload_symlink = _make_user_step(text="y", medias=[{"mime": "image/png", "path": link_path}])
        _write_db(s.db_path, [(0, 14, 3, payload_outside), (1, 14, 3, payload_symlink)])

        self.assertEqual(self.request("GET", f"/v1/sessions/{sid}/media/s0/0")[0], 404)
        self.assertEqual(self.request("GET", f"/v1/sessions/{sid}/media/s1/0")[0], 404)
        self.assertEqual(self.request("GET", f"/v1/sessions/{sid}/media/bad/0")[0], 400)
        self.assertEqual(self.request("GET", f"/v1/sessions/{sid}/media/s0/bad")[0], 400)
        self.assertEqual(self.request("GET", f"/v1/sessions/{sid}/media/s0/99")[0], 404)

        # 2) /uploads/ traversal and symlink escape
        sess_uploads = os.path.join(self.uploads_dir, sid)
        os.makedirs(sess_uploads, exist_ok=True)
        up_link = os.path.join(sess_uploads, "escape.txt")
        os.symlink(secret_file, up_link)

        self.assertEqual(self.request("GET", f"/v1/sessions/{sid}/uploads/..")[0], 400)
        self.assertEqual(self.request("GET", f"/v1/sessions/{sid}/uploads/{urllib.parse.quote('../secret.txt', safe='')}")[0], 400)
        self.assertEqual(self.request("GET", f"/v1/sessions/{sid}/uploads/escape.txt")[0], 404)

        # 3) Malformed base64 returns 400, not 500
        code, _, raw = self.request(
            "POST",
            f"/v1/sessions/{sid}/messages",
            body={"text": "hi", "attachments": [{"name": "a.png", "mime": "image/png", "data": "!!!not-base64!!!"}]},
        )
        self.assertEqual(code, 400)
        self.assertIn("base64", json.loads(raw)["error"])

        # 4) Filename ".." sanitized safely
        s.turn = True
        code, _, raw = self.request(
            "POST",
            f"/v1/sessions/{sid}/messages",
            body={"text": "hi", "attachments": [{"name": "..", "mime": "text/plain", "data": base64.b64encode(b"ok").decode()}]},
        )
        self.assertEqual(code, 202)
        self.assertEqual(json.loads(raw)["item"]["attachments"], ["file"])

        # 5) Content-Length > MAX_BODY_BYTES returns 413
        code, _, raw = self.request(
            "POST",
            f"/v1/sessions/{sid}/messages",
            body=b"",
            headers={"Content-Type": "application/json", "Content-Length": str(runner.MAX_BODY_BYTES + 1)},
        )
        self.assertEqual(code, 413)
        self.assertIn("too large", json.loads(raw)["error"])

        # 6) sid path traversal via %2F cannot reach ../conversation_summaries.db
        summaries_db = os.path.join(self.cli_dir, "conversation_summaries.db")
        _write_db(summaries_db, [])
        traversal_sid = urllib.parse.quote("../conversation_summaries", safe="")
        self.assertEqual(self.request("GET", f"/v1/sessions/{traversal_sid}")[0], 404)
        self.assertEqual(
            self.request(
                "POST",
                f"/v1/sessions/{traversal_sid}/messages",
                body={"text": "escape", "attachments": [{"name": "a.txt", "mime": "text/plain", "data": base64.b64encode(b"x").decode()}]},
            )[0],
            404,
        )
        self.assertNotIn("../conversation_summaries", runner.STORE.sessions)
        self.assertFalse(os.path.exists(os.path.join(self.state_dir, "conversation_summaries")))

    def test_sniff_mime_empty_fallback_and_extension_guess_and_uppercase_mime(self):
        # Explicit fallback="" must return "" so mimetypes.guess_type is reachable
        self.assertEqual(runner.sniff_mime(b"hello world", ""), "")
        self.assertEqual(runner.sniff_mime(b"hello world"), "application/octet-stream")

        sid = "cli-mime-1"
        s = self._create_cli_session(
            sid,
            [(0, 14, 3, _make_user_step(text="", medias=[{"path": "/tmp/fake/photo.png"}]))],
        )
        code, _, raw = self.request("GET", f"/v1/sessions/{sid}")
        self.assertEqual(code, 200)
        it = json.loads(raw)["session"]["items"][0]
        self.assertEqual(it["media"][0]["mime"], "image/png")

        # /uploads/<file>.txt should return text/plain via mimetypes.guess_type, not application/octet-stream
        sess_uploads = os.path.join(self.uploads_dir, sid)
        os.makedirs(sess_uploads, exist_ok=True)
        with open(os.path.join(sess_uploads, "123-0-abcdef-notes.txt"), "wb") as f:
            f.write(b"plain text content")
        code, hdrs, data = self.request("GET", f"/v1/sessions/{sid}/uploads/123-0-abcdef-notes.txt")
        self.assertEqual(code, 200)
        self.assertEqual(data, b"plain text content")
        self.assertEqual(hdrs.get("Content-Type"), "text/plain")

        # Uppercase IMAGE/PNG in Store.send treated as image
        s.loaded = True
        s.turn = True
        png = _make_png((12, 34, 56))
        code, _, raw = self.request(
            "POST",
            f"/v1/sessions/{sid}/messages",
            body={"text": "upper", "attachments": [{"name": "UP.PNG", "mime": "IMAGE/PNG", "data": base64.b64encode(png).decode()}]},
        )
        self.assertEqual(code, 202)
        item = json.loads(raw)["item"]
        self.assertEqual(len(item["media"]), 1)
        self.assertEqual(s.sent[item["id"]][-1]["type"], "image")

        # Malformed varint in f2/f6 of f19.f9 must not crash bytes()
        bad_media_msg = _pb_bytes(1, "image/png") + _pb_varint(2, 42) + _pb_varint(6, 99)
        bad_step = _pb_varint(1, 14) + _pb_varint(4, 3) + _pb_bytes(19, _pb_bytes(9, bad_media_msg))
        _write_db(s.db_path, [(1, 14, 3, bad_step)])
        self.assertEqual(self.request("GET", f"/v1/sessions/{sid}/media/s1/0")[0], 404)
        self.assertEqual(self.request("GET", f"/v1/sessions/{sid}/media/s1/0?thumb=1")[0], 404)

    def test_message_to_a_turn_parked_in_swarm_wait_stops_the_wait_and_prompts(self):
        sid = "cli-parked-1"
        s = self._create_cli_session(sid, [])
        s.loaded = True
        s.turn = True
        s.last_step = (132, 1, "swarm_wait")
        # Even a message meant to queue behind the turn (⌘⏎): the turn would never end.
        code, _, raw = self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "are you there?", "invert": True})
        self.assertEqual(code, 202)
        self.assertFalse(json.loads(raw)["item"].get("queued"))
        self.assertIn("session/cancel", [m for m, _ in self.acp_notifies])
        deadline = time.time() + 3
        while time.time() < deadline and not any(m == "session/prompt" for m, _ in self.acp_calls):
            time.sleep(0.05)
        self.assertTrue(any(m == "session/prompt" for m, _ in self.acp_calls))

    def test_queued_live_item_not_dropped_when_earlier_step_lands_and_steer_merges(self):
        sid = "cli-queue-1"
        s = self._create_cli_session(sid, [])
        s.loaded = True
        png1 = _make_png((200, 10, 10))
        png2 = _make_png((10, 10, 200))

        # Block first ACP session/prompt until released so live2 stays queued while live1 lands in .db
        started = threading.Event()
        release = threading.Event()
        prompts_seen = []

        def blocking_call(method, params, timeout=600, ready=True, account=None):
            if method == "session/prompt":
                prompts_seen.append(params["prompt"])
                if len(prompts_seen) == 1:
                    started.set()
                    release.wait(timeout=5)
                return {"stopReason": "end_turn"}
            return {}

        runner.ACP.call = blocking_call

        c1, _, r1 = self.request(
            "POST",
            f"/v1/sessions/{sid}/messages",
            body={"text": "first", "attachments": [{"name": "a.png", "mime": "image/png", "data": base64.b64encode(png1).decode()}]},
        )
        self.assertEqual(c1, 202)
        live1 = json.loads(r1)["item"]
        self.assertTrue(started.wait(timeout=3))

        # Send live2 (queued) while live1 has not yet been written to .db (both have base=0)
        c2, _, r2 = self.request(
            "POST",
            f"/v1/sessions/{sid}/messages",
            body={"text": "second", "attachments": [{"name": "b.png", "mime": "image/png", "data": base64.b64encode(png2).decode()}], "invert": True},
        )
        self.assertEqual(c2, 202)
        live2 = json.loads(r2)["item"]
        self.assertTrue(live2.get("queued"))

        # Now live1 lands in .db (user_steps -> 1); live1 should drop, live2 MUST remain visible while queued!
        _write_db(s.db_path, [(0, 14, 3, _make_user_step(text="first", medias=[{"mime": "image/png", "inline": png1, "name": "a.png"}]))])
        s.db_stamp = None
        code, _, raw = self.request("GET", f"/v1/sessions/{sid}")
        self.assertEqual(code, 200)
        items = json.loads(raw)["session"]["items"]
        ids = [i["id"] for i in items]
        self.assertIn("s0", ids)
        self.assertNotIn(live1["id"], ids)
        self.assertIn(live2["id"], ids)
        live2_now = next(i for i in items if i["id"] == live2["id"])
        self.assertEqual(len(live2_now["media"]), 1)

        # Release first prompt -> _prompt dispatches live2 with updated base=1
        release.set()
        for _ in range(50):
            if len(prompts_seen) >= 2 and not s.turn:
                break
            import time
            time.sleep(0.05)
        self.assertEqual(len(prompts_seen), 2)

        # Now live2 lands in .db as s1 (user_steps -> 2) -> live2 drops cleanly and s1 takes over
        _write_db(
            s.db_path,
            [
                (0, 14, 3, _make_user_step(text="first", medias=[{"mime": "image/png", "inline": png1, "name": "a.png"}])),
                (1, 14, 3, _make_user_step(text="second", medias=[{"mime": "image/png", "inline": png2, "name": "b.png"}])),
            ],
        )
        s.db_stamp = None
        code, _, raw = self.request("GET", f"/v1/sessions/{sid}")
        self.assertEqual(code, 200)
        items = json.loads(raw)["session"]["items"]
        self.assertEqual([i["id"] for i in items], ["s0", "s1"])
        self.assertEqual(items[1]["media"][0]["url"], f"/v1/sessions/{sid}/media/s1/0")

    def test_queued_message_drains_when_agy_turn_answers_with_open_prompt(self):
        # When an agy conversation has an armed schedule or background task, session/prompt stays open
        # after the agent finishes answering. A queued message must still be dispatched once the turn
        # becomes answered, without cancelling the schedule, and even if an earlier overlapping prompt
        # already returned while inflight stayed > 0.
        sid = "cli-queue-answered-1"
        s = self._create_cli_session(sid, [])
        s.loaded = True

        started = threading.Event()
        release = threading.Event()
        prompts_seen = []

        def hanging_call(method, params, timeout=600, ready=True, account=None):
            if method == "session/prompt":
                prompts_seen.append(params["prompt"])
                if len(prompts_seen) == 1:
                    started.set()
                    release.wait(timeout=5)
                return {"stopReason": "end_turn"}
            return {}

        runner.ACP.call = hanging_call

        # 1. Start turn 1 (session/prompt stays open, mimicking an armed schedule).
        c1, _, _ = self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "first"})
        self.assertEqual(c1, 202)
        self.assertTrue(started.wait(timeout=3))

        # 2. Queue a message with invert=True while turn 1 is busy.
        c2, _, r2 = self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "queued follow-up", "invert": True})
        self.assertEqual(c2, 202)
        live_q = json.loads(r2)["item"]
        self.assertTrue(live_q.get("queued"))

        # Turn 1 is still busy (just wrote reply < ANSWERED_AFTER ago): must NOT drain yet.
        s.user_steps = 1
        s.last_step = (15, 3, None)
        s.updated = time.time()
        runner.STORE.drain_idle_queues()
        self.assertEqual(len(prompts_seen), 1)
        self.assertEqual(len(s.queue), 1)

        # Turn 1 has stood answered for >= ANSWERED_AFTER -> drain_idle_queues dispatches without cancel.
        s.updated = time.time() - runner.ANSWERED_AFTER - 2
        self.assertTrue(s.answered)
        self.assertFalse(s.busy)
        runner.STORE.drain_idle_queues()
        # Immediately after dequeueing, the message is unqueued in s.pending so s.answered flips False.
        self.assertFalse(s.answered)
        self.assertTrue(s.busy)
        self.assertEqual(len(s.queue), 0)

        for _ in range(60):
            if len(prompts_seen) >= 2:
                break
            time.sleep(0.05)
        self.assertEqual(len(prompts_seen), 2)
        self.assertIn("queued follow-up", prompts_seen[1][0]["text"])
        self.assertNotIn("session/cancel", [m for m, _ in self.acp_notifies])
        release.set()

    def test_send_to_answered_open_prompt_does_not_queue_or_cancel(self):
        # An agy conversation whose previous session/prompt never returned (schedule) is already idle
        # once s.answered is True: even invert=True (or queue setting) sends right away without cancel.
        sid = "cli-answered-direct-1"
        s = self._create_cli_session(sid, [])
        s.loaded = True
        s.turn = True
        s.inflight = 1
        s.last_step = (15, 3, None)
        s.updated = time.time() - runner.ANSWERED_AFTER - 5
        self.assertTrue(s.answered)
        self.assertFalse(s.busy)

        code, _, raw = self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "new message", "invert": True})
        self.assertEqual(code, 202)
        item = json.loads(raw)["item"]
        self.assertFalse(item.get("queued"))
        self.assertNotIn("session/cancel", [m for m, _ in self.acp_notifies])
        deadline = time.time() + 3
        while time.time() < deadline and not any(m == "session/prompt" for m, _ in self.acp_calls):
            time.sleep(0.05)
        self.assertTrue(any(m == "session/prompt" for m, _ in self.acp_calls))

    def test_two_explicitly_queued_messages_dispatch_one_by_one_and_meta_reports_steering(self):
        # /v1/meta reports the current steering setting so the app predicts queue vs steer accurately.
        code, _, raw = self.request("GET", "/v1/meta")
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(raw)["steering"])

        sid = "cli-queue-fifo-1"
        s = self._create_cli_session(sid, [])
        s.loaded = True
        started = threading.Event()
        release = threading.Event()
        prompts = []

        def controlled(method, params, timeout=600, ready=True, account=None):
            if method == "session/prompt":
                prompts.append(params["prompt"][0]["text"])
                if len(prompts) == 1:
                    started.set()
                    release.wait(timeout=5)
                return {"stopReason": "end_turn"}
            return {}

        runner.ACP.call = controlled
        self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "first"})
        self.assertTrue(started.wait(timeout=3))
        self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "q1", "invert": True})
        self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "q2", "invert": True})
        release.set()
        for _ in range(80):
            if len(prompts) >= 3 and not s.turn:
                break
            time.sleep(0.05)
        self.assertEqual(len(prompts), 3)
        self.assertIn("q1", prompts[1])
        self.assertNotIn("q2", prompts[1])
        self.assertIn("q2", prompts[2])

    def _restart_runner(self, sid):
        """A new runner process over the same files: agy (and its turns) live on, the runner's memory is gone."""
        runner.STORE.save_pending()
        runner.STORE = runner.Store()
        s = runner.STORE.get(sid, "cli")
        s.read_db()
        runner.STORE.restore_pending()
        return s

    def test_steer_survives_runner_restart_until_agy_writes_it(self):
        # 2026-12-03: a message steered into a working agy turn vanished from the app when the runner restarted
        # (a deploy) before agy took it in at its next step, and came back half a minute later.
        sid = "cli-restart-steer-1"
        s = self._create_cli_session(sid, [(0, 14, 3, _make_user_step(text="first"))])
        s.read_db()
        s.loaded = True
        hold = threading.Event()

        def held(method, params, timeout=600, ready=True, account=None):
            if method == "session/prompt":
                hold.wait(timeout=5)
            return {"stopReason": "end_turn"}

        runner.ACP.call = held
        code, _, raw = self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "换个账号就好了。"})
        self.assertEqual(code, 202)
        live = json.loads(raw)["item"]
        try:
            s = self._restart_runner(sid)
            s.running, s.updated = True, time.time()  # agy is still running a tool
            for p in s.pending:
                p["ts"] -= 60  # past the 30 s any unsent message is kept for
            ids = [i["id"] for i in s.items()]
            self.assertIn(live["id"], ids)
            self.assertNotIn("restored", next(i for i in s.items() if i["id"] == live["id"]))
            self.assertEqual(s.queue, [])  # it reached agy before the restart: never sent twice

            # agy takes it in: its saved copy replaces the bubble.
            _write_db(s.db_path, [(0, 14, 3, _make_user_step(text="first")), (1, 14, 3, _make_user_step(text="换个账号就好了。"))])
            s.db_stamp = None
            s.read_db()
            ids = [i["id"] for i in s.items()]
            self.assertNotIn(live["id"], ids)
            self.assertIn("s1", ids)
        finally:
            hold.set()

    def test_queued_message_survives_runner_restart_and_is_sent_after_the_turn(self):
        sid = "cli-restart-queue-1"
        s = self._create_cli_session(sid, [])
        s.loaded = True
        hold = threading.Event()
        prompts = []

        def held(method, params, timeout=600, ready=True, account=None):
            if method == "session/prompt":
                prompts.append(params["prompt"][0]["text"])
                if len(prompts) == 1:
                    hold.wait(timeout=5)
            return {"stopReason": "end_turn"}

        runner.ACP.call = held
        try:
            self.assertEqual(self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "first"})[0], 202)
            code, _, raw = self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "later", "invert": True})
            self.assertEqual(code, 202)
            queued = json.loads(raw)["item"]
            self.assertTrue(queued.get("queued"))

            s = self._restart_runner(sid)
            s.loaded = True
            self.assertEqual([q["id"] for q in s.queue], [queued["id"]])
            self.assertTrue(next(i for i in s.items() if i["id"] == queued["id"]).get("queued"))
            # A new message after the restart does not take a restored message's id.
            self.assertGreaterEqual(runner.STORE.live_seq, int(queued["id"][4:]))

            # The turn ahead of it is still at work: it waits.
            s.running, s.updated = True, time.time()
            runner.STORE.drain_idle_queues()
            self.assertEqual(len(s.queue), 1)

            # The turn ends: it goes out.
            s.running = False
            s.last_step = (15, 3, None)
            s.updated = time.time() - runner.ANSWERED_AFTER - 2
            runner.STORE.drain_idle_queues()
            for _ in range(60):
                if len(prompts) >= 2:
                    break
                time.sleep(0.05)
            self.assertEqual(len(prompts), 2)
            self.assertIn("later", prompts[1])
        finally:
            hold.set()

    def test_consecutive_steers_on_busy_session_never_mark_queued(self):
        # Sending a second normal (steer) message while a turn is busy (e.g. Claude Code or non-native
        # steer) cancels the running turn and holds the message briefly in s.queue until cancel returns,
        # but must NOT mark it queued=True (otherwise the UI flashes it in the Queued tray then back
        # into a blue bubble). Explicitly queueing (invert=True) still marks queued=True.
        sid = "cli-steer-no-queue-1"
        s = self._create_cli_session(sid, [])
        s.loaded = True
        started = threading.Event()
        release = threading.Event()
        prompts = []

        def controlled(method, params, timeout=600, ready=True, account=None):
            if method == "session/prompt":
                prompts.append(params["prompt"][0]["text"])
                if len(prompts) == 1:
                    started.set()
                    release.wait(timeout=5)
                    return {"stopReason": "cancelled"}
                return {"stopReason": "end_turn"}
            return {}

        runner.ACP.call = controlled
        c1, _, _ = self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "first"})
        self.assertEqual(c1, 202)
        self.assertTrue(started.wait(timeout=3))

        # Second normal steer message while turn 1 is still active: must NOT be marked queued.
        c2, _, r2 = self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "second steer"})
        self.assertEqual(c2, 202)
        live2 = json.loads(r2)["item"]
        self.assertFalse(live2.get("queued"))
        self.assertIn("session/cancel", [m for m, _ in self.acp_notifies])

        # Even if turn 1's user step lands in .db before cancel finishes, live2 stays visible in pending.
        _write_db(s.db_path, [(0, 14, 3, _make_user_step(text="first"))])
        s.db_stamp = None
        _, _, raw = self.request("GET", f"/v1/sessions/{sid}")
        items = json.loads(raw)["session"]["items"]
        live2_item = next((i for i in items if i["id"] == live2["id"]), None)
        self.assertIsNotNone(live2_item)
        self.assertFalse(live2_item.get("queued"))

        # Third message with invert=True (explicit queue) DOES mark queued=True.
        c3, _, r3 = self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "third queued", "invert": True})
        self.assertEqual(c3, 202)
        self.assertTrue(json.loads(r3)["item"].get("queued"))

        release.set()
        for _ in range(80):
            if len(prompts) >= 3 and not s.turn:
                break
            time.sleep(0.05)
        self.assertEqual(len(prompts), 3)
        self.assertIn("second steer", prompts[1])
        self.assertIn("third queued", prompts[2])

    def test_native_steer_into_a_running_turn_is_marked_behind(self):
        # app-bugs#198: agy takes a message sent mid-turn only at its next step, minutes later while the
        # model writes a long tool call. The live copy says so (behind), so the app shows it waiting
        # behind that step instead of stuck on "Hand over". The turn's own first message is not behind.
        sid = "cli-steer-behind-1"
        s = self._create_cli_session(sid, [])
        s.loaded = True
        started = threading.Event()
        release = threading.Event()
        prompts = []

        def controlled(method, params, timeout=600, ready=True, account=None):
            if method == "session/prompt":
                prompts.append(params["prompt"][0]["text"])
                if len(prompts) == 1:
                    started.set()
                    release.wait(timeout=5)
                return {"stopReason": "end_turn"}
            return {}

        runner.ACP.call = controlled
        orig = runner.agy_steers
        runner.agy_steers = lambda: True
        try:
            c1, _, r1 = self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "first"})
            self.assertEqual(c1, 202)
            self.assertFalse(json.loads(r1)["item"].get("behind"))
            self.assertTrue(started.wait(timeout=3))
            self.assertTrue(s.busy)
            c2, _, r2 = self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "second"})
            self.assertEqual(c2, 202)
            live2 = json.loads(r2)["item"]
            self.assertTrue(live2.get("behind"))
            self.assertFalse(live2.get("queued"))
            self.assertNotIn("session/cancel", [m for m, _ in self.acp_notifies])
            _, _, raw = self.request("GET", f"/v1/sessions/{sid}")
            items = json.loads(raw)["session"]["items"]
            self.assertTrue(next(i for i in items if i["id"] == live2["id"]).get("behind"))
        finally:
            runner.agy_steers = orig
            release.set()

    def test_joining_a_swarm_loads_the_conversation_into_the_coordinators_process(self):
        # A chat loaded in its own folder's agy that joins a coordinator in another folder is served by
        # that folder's process from then on, which has never loaded it ("Session not found").
        import time

        own, theirs = tempfile.mkdtemp(), tempfile.mkdtemp()
        coord = self._create_cli_session("cli-coord-1", [])
        coord.cwd = theirs
        s = self._create_cli_session("cli-joins-1", [])
        s.cwd = own
        s.loaded = True
        self.assertTrue(s.loaded)
        s.meta["parent"] = coord.id
        self.assertFalse(s.loaded)

        self.fake_acp.cwd = os.path.realpath(theirs)
        code, _, _ = self.request("POST", f"/v1/sessions/{s.id}/messages", body={"text": "hi"})
        self.assertEqual(code, 202)
        for _ in range(100):
            if any(m == "session/prompt" for m, _ in self.acp_calls):
                break
            time.sleep(0.02)
        self.assertEqual([m for m, _ in self.acp_calls], ["session/load", "session/prompt"])
        self.assertTrue(s.loaded)

    def test_users_messages_reach_the_agent_with_the_time_he_sent_them(self):
        import time

        s = self._create_cli_session("cli-sent-at-1", [])
        sends = [({"text": "@parser 看一下"}, True), ({"text": "/swarm 修 bug"}, False),
                 ({"text": "board says hi", "by": "board"}, False)]
        for body, stamped in sends:
            self.acp_calls.clear()
            code, _, raw = self.request("POST", f"/v1/sessions/{s.id}/messages", body=body)
            self.assertEqual(code, 202)
            self.assertEqual(json.loads(raw)["item"]["text"], body["text"])  # the bubble has no time
            for _ in range(100):
                if any(m == "session/prompt" for m, _ in self.acp_calls):
                    break
                time.sleep(0.02)
            prompt = next(p for m, p in self.acp_calls if m == "session/prompt")["prompt"]
            text = prompt[0]["text"]
            self.assertTrue(text.startswith(body["text"]))
            self.assertEqual("<sent-at>" in text, stamped, text)
            if stamped:
                self.assertRegex(text, r"\n\n<sent-at>\d{4}-\d\d-\d\d \d\d:\d\d \(Asia/Shanghai\)</sent-at>$")
                self.assertEqual(runner.strip_hidden_blocks(text), body["text"])
            for _ in range(100):
                if not s.turn:
                    break
                time.sleep(0.02)

    def test_send_returns_202_immediately_on_slow_ensure_loaded_and_handles_load_failure(self):
        import time

        sid = "cli-async-load-1"
        s = self._create_cli_session(sid, [])
        self.assertFalse(s.loaded)

        load_started = threading.Event()
        allow_load = threading.Event()
        prompt_done = threading.Event()
        calls = []

        def slow_call(method, params, timeout=600, ready=True, account=None):
            calls.append((method, params))
            if method == "session/load":
                load_started.set()
                allow_load.wait(timeout=5)
                return {"models": {"currentModelId": "default-model", "availableModels": []}}
            if method == "session/prompt":
                prompt_done.set()
                return {"stopReason": "end_turn"}
            return {}

        runner.ACP.call = slow_call

        t0 = time.monotonic()
        code, _, raw = self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "fast send"})
        elapsed_ms = (time.monotonic() - t0) * 1000
        self.assertEqual(code, 202)
        self.assertLess(elapsed_ms, 150.0)
        item = json.loads(raw)["item"]
        self.assertTrue(item["id"].startswith("live"))
        self.assertTrue(load_started.wait(timeout=2))
        self.assertFalse(s.loaded)

        # Release background load -> should load then prompt and clear turn
        allow_load.set()
        self.assertTrue(prompt_done.wait(timeout=3))
        for _ in range(50):
            if not s.turn and s.loaded:
                break
            time.sleep(0.02)
        self.assertTrue(s.loaded)
        self.assertFalse(s.turn)
        self.assertEqual([m for m, _ in calls], ["session/load", "session/prompt"])

        # Failure path: background ensure_loaded failure emits error item, clears turn & queue, does not deadlock
        sid_fail = "cli-async-fail-1"
        s_fail = self._create_cli_session(sid_fail, [])
        fail_started = threading.Event()
        allow_fail = threading.Event()

        def failing_call(method, params, timeout=600, ready=True, account=None):
            if method == "session/load":
                fail_started.set()
                allow_fail.wait(timeout=5)
                raise runner.AcpError("load boom")
            return {"stopReason": "end_turn"}

        runner.ACP.call = failing_call
        seq_before = runner.EVENTS.seq

        t0 = time.monotonic()
        c1, _, _ = self.request("POST", f"/v1/sessions/{sid_fail}/messages", body={"text": "first"})
        self.assertEqual(c1, 202)
        self.assertLess((time.monotonic() - t0) * 1000, 150.0)
        self.assertTrue(fail_started.wait(timeout=2))

        # Queue a second message while ensure_loaded is blocked
        c2, _, r2 = self.request("POST", f"/v1/sessions/{sid_fail}/messages", body={"text": "queued second", "invert": True})
        self.assertEqual(c2, 202)
        self.assertTrue(json.loads(r2)["item"].get("queued"))

        allow_fail.set()
        for _ in range(50):
            if not s_fail.turn:
                break
            time.sleep(0.02)
        self.assertFalse(s_fail.turn)
        self.assertEqual(s_fail.queue, [])
        self.assertEqual(s_fail.sent, {})
        evs = runner.EVENTS.since(seq_before, 0.05)
        err_items = [
            it
            for ev in evs
            if ev.get("type") == "items" and ev.get("session") == sid_fail
            for it in ev.get("upsert") or []
            if it.get("kind") == "error"
        ]
        self.assertTrue(any("load boom" in it.get("text", "") for it in err_items))

    def test_prompt_has_no_deadline_and_its_error_leaves_with_the_next_message(self):
        import time

        sid = "cli-steer-timeout-1"
        s = self._create_cli_session(sid, [])
        s.loaded = True
        timeouts = []

        def failing_call(method, params, timeout=600, ready=True, account=None):
            timeouts.append((method, timeout))
            raise runner.AcpError("agy restarted")

        runner.ACP.call = failing_call
        c, _, _ = self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "steer"})
        self.assertEqual(c, 202)
        for _ in range(100):
            if any(p.get("kind") == "error" for p in s.pending) and not s.turn:
                break
            time.sleep(0.02)
        # A coordinator's turn can stay open longer than any deadline: the prompt waits for agy.
        self.assertIn(("session/prompt", None), timeouts)
        err = next(p for p in s.pending if p.get("kind") == "error")
        self.assertIn(err, s.pending)
        s.user_steps += 1  # the failed prompt's own message lands in the file
        s.items()
        self.assertIn(err, s.pending)
        s.user_steps += 1  # the next message: the old error must not hang under it
        s.items()
        self.assertNotIn(err, s.pending)

    def test_stale_pending_error_cleared_on_new_turn_reply_or_chunk(self):
        import time

        sid = "cli-stale-err-1"
        s = self._create_cli_session(sid, [])
        s.loaded = True
        fail_now = [True]

        def acp_call(method, params, timeout=600, ready=True, account=None):
            if method == "session/prompt":
                if fail_now[0]:
                    raise runner.AcpError("Internal error: You've hit your 5-hour limit")
                return {"stopReason": "end_turn"}
            return {}

        runner.ACP.call = acp_call

        # 1. Failed turn where the user step never lands on disk (user_steps stays 0, err.base == 1).
        c, _, _ = self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "first"})
        self.assertEqual(c, 202)
        for _ in range(100):
            if any(p.get("kind") == "error" for p in s.pending) and not s.turn:
                break
            time.sleep(0.02)
        err1 = next(p for p in s.pending if p.get("kind") == "error")
        # planner_base is internal and must not leak into wire items.
        wire_err = next(it for it in s.items() if it["id"] == err1["id"])
        self.assertNotIn("planner_base", wire_err)
        s.flush()

        # 2. Next turn is sent and succeeds while user_steps only reaches 1 (== err1["base"]):
        #    the old error must be cleared immediately and removed via SSE, not hang under the reply.
        seq_before = runner.EVENTS.seq
        fail_now[0] = False
        c2, _, _ = self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "second"})
        self.assertEqual(c2, 202)
        self.assertFalse(any(p.get("kind") == "error" for p in s.pending))
        for _ in range(100):
            if not s.turn:
                break
            time.sleep(0.02)
        s.user_steps = 1
        s.flush()
        self.assertFalse(any(it.get("kind") == "error" for it in s.items()))
        evs = runner.EVENTS.since(seq_before, 0.05)
        removed = [rid for ev in evs if ev.get("type") == "items" and ev.get("session") == sid for rid in (ev.get("remove") or [])]
        self.assertIn(err1["id"], removed)

        # 3. Failed turn followed by an out-of-band reply (planner_done advances without send()):
        #    even if user_steps did not advance past base, items() drops the stale error.
        fail_now[0] = True
        c3, _, _ = self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "third"})
        self.assertEqual(c3, 202)
        for _ in range(100):
            if any(p.get("kind") == "error" for p in s.pending) and not s.turn:
                break
            time.sleep(0.02)
        err2 = next(p for p in s.pending if p.get("kind") == "error")
        self.assertIn(err2, s.pending)
        s.planner_done += 1
        s.items()
        self.assertNotIn(err2, s.pending)

        # 4. Failed turn followed by a live streaming chunk (Session.chunk) clears the stale error.
        c4, _, _ = self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "fourth"})
        self.assertEqual(c4, 202)
        for _ in range(100):
            if any(p.get("kind") == "error" for p in s.pending) and not s.turn:
                break
            time.sleep(0.02)
        self.assertTrue(any(p.get("kind") == "error" for p in s.pending))
        s.chunk("agent", "new reply")
        self.assertFalse(any(p.get("kind") == "error" for p in s.pending))

        # 5. Failed turn that already wrote a partial planner step before failing keeps its own error.
        steps = [
            (0, 14, 3, _make_user_step(text="fifth")),
            (1, 15, 3, _make_planner_step(thought="partial")),
        ]
        def fail_after_writing(method, params, timeout=600, ready=True, account=None):
            if method == "session/prompt":
                _write_db(s.db_path, steps)
                raise runner.AcpError("Internal error: boom")
            return {}

        runner.ACP.call = fail_after_writing
        c5, _, _ = self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "fifth"})
        self.assertEqual(c5, 202)
        for _ in range(100):
            if any(p.get("kind") == "error" for p in s.pending) and not s.turn:
                break
            time.sleep(0.02)
        err3 = next(p for p in s.pending if p.get("kind") == "error")
        self.assertIn("Internal error: boom", err3["text"])
        self.assertEqual(s.planner_done, 1)
        self.assertEqual(err3["planner_base"], 1)
        s.read_db()
        s.items()
        self.assertIn(err3, s.pending)

    def test_slim_session_pagination_full_item_and_swarms_endpoint(self):
        coord = "coord-slim-1"
        wid = "worker-slim-1"
        long_thought = ("First line of deep reasoning\n" + ("detailed thought body " * 80)).strip()
        long_output = "X" * 500
        long_cmd = "echo " + ("Y" * 500)
        long_post = "Z" * 500

        steps = [
            (0, 14, 3, _make_user_step(text="Please investigate")),
            (1, 15, 3, _make_planner_step(thought=long_thought, answer="Initial answer")),
            (2, 132, 3, _make_tool_step(name="run_command", command=long_cmd, output=long_output, summary="run test")),
            (3, 132, 3, _make_tool_step(name="post_message", args={"text": long_post}, verb="Posted", summary="board", command=None, output="posted")),
            (4, 15, 3, _make_planner_step(thought="", answer="Final summary")),
        ]
        self._create_cli_session(coord, [(0, 14, 3, _make_user_step(text="Start swarm"))])
        self._create_cli_session(wid, steps)

        runner.STORE.show_group({
            "session": coord, "title": "Perf Swarm",
            "members": [{"name": "worker-a", "session": wid}],
            "posts": [{"seq": 1, "agent": "worker-a", "text": "B" * 600}],
        })

        # 1) Default GET (always slim, no inline swarm_detail unless include_swarm=1)
        code, _, raw_full = self.request("GET", f"/v1/sessions/{wid}?include_swarm=1")
        self.assertEqual(code, 200)
        doc_full = json.loads(raw_full)
        self.assertFalse(doc_full["has_older"])
        self.assertIn("swarm_detail", doc_full["session"])
        full_items = doc_full["session"]["items"]
        self.assertEqual([i["id"] for i in full_items], ["s0", "s1t", "s1a", "s2", "s3", "s4a"])
        self.assertNotIn("output", full_items[3]["tool"])
        self.assertEqual(full_items[4]["tool"]["post"], long_post)
        # The map's member card: thoughts and tool calls, the board post left out, long text clipped.
        recent = runner.STORE.swarm_detail(coord)["members"][0]["recent"]
        self.assertEqual([r["kind"] for r in recent], ["thought", "tool"])
        self.assertTrue(recent[0]["text"].startswith("First line of deep reasoning") and len(recent[0]["text"]) < 240)
        self.assertEqual(recent[1]["icon"], "terminal")

        # 2) Slim + limit=2: omits swarm_detail, trims tool & thought, paginates cleanly with before=<oldest_id>
        code, _, raw_p1 = self.request("GET", f"/v1/sessions/{wid}?limit=2")
        self.assertEqual(code, 200)
        p1 = json.loads(raw_p1)
        self.assertNotIn("swarm_detail", p1["session"])
        self.assertTrue(p1["has_older"])
        self.assertEqual(p1["oldest_id"], "s3")
        self.assertEqual([i["id"] for i in p1["session"]["items"]], ["s3", "s4a"])
        # s3 tool stripped of output/args, but the board post itself stays: the board card shows it
        s3_tool = p1["session"]["items"][0]["tool"]
        self.assertEqual(s3_tool["name"], "post_message")
        for dropped in ("output", "args", "command", "cwd", "exit"):
            self.assertNotIn(dropped, s3_tool)
        self.assertEqual(s3_tool["post"], long_post)
        # s4a agent kept intact
        self.assertEqual(p1["session"]["items"][1]["text"], "Final summary")

        # Page 2 with before=s3
        code, _, raw_p2 = self.request("GET", f"/v1/sessions/{wid}?slim=1&limit=2&before=s3")
        self.assertEqual(code, 200)
        p2 = json.loads(raw_p2)
        self.assertTrue(p2["has_older"])
        self.assertEqual(p2["oldest_id"], "s1a")
        self.assertEqual([i["id"] for i in p2["session"]["items"]], ["s1a", "s2"])
        self.assertEqual(p2["session"]["items"][0]["text"], "Initial answer")
        self.assertNotIn("output", p2["session"]["items"][1]["tool"])
        self.assertNotIn("command", p2["session"]["items"][1]["tool"])

        # Page 3 with before=s1a
        code, _, raw_p3 = self.request("GET", f"/v1/sessions/{wid}?slim=1&limit=2&before=s1a")
        self.assertEqual(code, 200)
        p3 = json.loads(raw_p3)
        self.assertFalse(p3["has_older"])
        self.assertEqual(p3["oldest_id"], "s0")
        self.assertEqual([i["id"] for i in p3["session"]["items"]], ["s0", "s1t"])
        slim_thought = p3["session"]["items"][1]["text"]
        self.assertTrue(slim_thought.startswith("First line of deep reasoning\n") and len(slim_thought) <= runner.SLIM_THOUGHT_MAX + 1)

        # Concatenating all pages reproduces exact order with zero duplicates or gaps
        combined = [i["id"] for i in (p3["session"]["items"] + p2["session"]["items"] + p1["session"]["items"])]
        self.assertEqual(combined, [i["id"] for i in full_items])

        # Numeric ord cursor also works
        s2_ord = p2["session"]["items"][1]["ord"]
        code, _, raw_ord = self.request("GET", f"/v1/sessions/{wid}?slim=1&limit=2&before={s2_ord}")
        self.assertEqual(code, 200)
        self.assertEqual([i["id"] for i in json.loads(raw_ord)["session"]["items"]], ["s1t", "s1a"])

        # include_swarm=1 overrides slim default
        code, _, raw_inc = self.request("GET", f"/v1/sessions/{wid}?slim=1&limit=2&include_swarm=1")
        self.assertEqual(code, 200)
        self.assertIn("swarm_detail", json.loads(raw_inc)["session"])

        # Full item endpoint still returns complete untruncated tool output and thought
        code, _, raw_tool = self.request("GET", f"/v1/sessions/{wid}/items/s2")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw_tool)["item"]["tool"]["output"], long_output)
        self.assertEqual(json.loads(raw_tool)["item"]["tool"]["command"], long_cmd)

        code, _, raw_th = self.request("GET", f"/v1/sessions/{wid}/items/s1t")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw_th)["item"]["text"], long_thought)

        # GET /v1/swarms/<coord> serves full board while clipping member.last_post preview
        code, _, raw_sw = self.request("GET", f"/v1/swarms/{coord}")
        self.assertEqual(code, 200)
        sw_doc = json.loads(raw_sw)["swarm"]
        self.assertEqual(sw_doc["id"], coord)
        self.assertEqual(sw_doc["board"][0]["text"], "B" * 600)
        self.assertLessEqual(len(sw_doc["members"][0]["last_post"]["text"]), runner.MEMBER_POST_PREVIEW_MAX + 4)

        self.assertEqual(self.request("GET", "/v1/swarms/nonexistent")[0], 404)
        self.assertEqual(self.request("GET", f"/v1/sessions/{wid}?limit=0")[0], 400)

    def test_hand_picked_icon_and_color(self):
        coord, wid = "coord-icon-1", "worker-icon-1"
        self._create_cli_session(coord, [(0, 14, 3, _make_user_step(text="Start swarm"))])
        self._create_cli_session(wid, [(0, 14, 3, _make_user_step(text="Audit the data"))])
        runner.STORE.show_group({"session": coord, "title": "Icons", "members": [{"name": "data-audit", "session": wid}]})

        code, _, _ = self.request("POST", f"/v1/sessions/{wid}/organize", {"shape": "hexagone", "face": "fier", "color": "#00A89E"})
        self.assertEqual(code, 200)
        member = runner.STORE.swarm_detail(coord)["members"][0]
        self.assertEqual((member["shape"], member["face"], member["color"]), ("hexagone", "fier", "#00A89E"))
        self.assertEqual(runner.STORE.sessions[wid].summary()["shape"], "hexagone")

        # Back to automatic: an empty value drops the choice, and the app picks again.
        self.request("POST", f"/v1/sessions/{wid}/organize", {"shape": "", "face": None, "color": None})
        member = runner.STORE.swarm_detail(coord)["members"][0]
        self.assertEqual((member["shape"], member["face"], member["color"]), (None, None, None))

    def test_agent_look_follows_the_agent(self):
        # An agent's mark is drawn from its name: a restart or another engine gives it a new conversation,
        # and what the user picked by hand goes with it; the runner hands out no colors of its own.
        self._create_cli_session("look-old", [(0, 14, 3, _make_user_step(text="old"))])
        self._create_cli_session("look-new", [(0, 14, 3, _make_user_step(text="new"))])
        self.request("POST", "/v1/sessions/look-old/organize", {"shape": "nuage", "color": "#2BA159"})
        with mock.patch.object(runner.STORE, "board_names", {}), mock.patch.object(runner.STORE, "board_labels", {}), \
                mock.patch.object(runner.STORE, "board_wakes", {}):
            runner.STORE.board_directory({"agents": {"face-seed": {"session": "look-old"}}})
            runner.STORE.board_directory({"agents": {"face-seed": {"session": "look-new"}}})
            mine = runner.STORE.org["sessions"]["look-new"]
            self.assertEqual((mine.get("shape"), mine.get("color"), mine.get("face")), ("nuage", "#2BA159", None))
            self.assertNotIn("auto_color", mine)
            with runner.STORE.lock:
                sender = runner.STORE._sender_locked(runner.STORE.sessions["look-new"])
            self.assertEqual((sender["key"], sender["member"]), ("face-seed", True))

    def test_sse_v3_member_deltas(self):
        coord, w1, w2 = "coord-v3", "worker-v3-a", "worker-v3-b"
        self._create_cli_session(coord, [(0, 14, 3, _make_user_step(text="coord"))])
        s1 = self._create_cli_session(w1, [(0, 14, 3, _make_user_step(text="a"))])
        self._create_cli_session(w2, [(0, 14, 3, _make_user_step(text="b"))])
        runner.STORE.show_group({
            "session": coord, "title": "V3",
            "members": [{"name": "alpha", "session": w1}, {"name": "beta", "session": w2}],
        })
        with runner.STORE.lock:
            runner.STORE.emit_swarms(quiet=True)

        seq0 = runner.EVENTS.seq
        with runner.STORE.lock:
            s1.updated = 13000.0
            runner.STORE.emit_swarms(quiet=False)
        v3 = runner.EVENTS.since(seq0, 0.05)
        self.assertEqual([e["type"] for e in v3], ["swarm_members_delta"])
        self.assertEqual([m["name"] for m in v3[0]["members"]], ["alpha"])
        self.assertEqual(sorted(v3[0]["names"]), ["alpha", "beta"])

    def test_sse_incremental_swarm_events_and_selective_dirty(self):
        coord = "coord-sse-1"
        wid = "worker-sse-1"
        other1 = "unrelated-1"
        other2 = "unrelated-2"

        s_coord = self._create_cli_session(coord, [(0, 14, 3, _make_user_step(text="coord"))])
        s_worker = self._create_cli_session(wid, [(0, 14, 3, _make_user_step(text="work"))])
        s_other1 = self._create_cli_session(other1, [(0, 14, 3, _make_user_step(text="o1"))])
        s_other2 = self._create_cli_session(other2, [(0, 14, 3, _make_user_step(text="o2"))])

        runner.STORE.show_group({
            "session": coord, "title": "Swarm V3",
            "members": [{"name": "alpha", "session": wid}],
            "posts": [{"seq": 1, "agent": "coordinator", "text": "post 1"}],
        })
        with runner.STORE.lock:
            runner.STORE.emit_swarms(quiet=True)
            for s in (s_coord, s_worker, s_other1, s_other2):
                s.dirty = False

        # 1) Member change -> emits swarm_members_delta
        seq0 = runner.EVENTS.seq
        with runner.STORE.lock:
            s_worker.updated = 12345.0
            runner.STORE.emit_swarms(quiet=False)

        evs = runner.EVENTS.since(seq0, 0.05)
        self.assertEqual([e["type"] for e in evs], ["swarm_members_delta"])
        self.assertEqual(evs[0]["id"], coord)
        self.assertNotIn("board", evs[0])
        self.assertEqual(len(evs[0]["members"]), 1)
        self.assertEqual(evs[0]["names"], ["alpha"])

        # 2) No change -> no duplicate events
        seq1 = runner.EVENTS.seq
        with runner.STORE.lock:
            runner.STORE.emit_swarms(quiet=False)
        self.assertEqual(runner.EVENTS.since(seq1, 0.01), [])

        # 3) Board append only -> show_group() does NOT dirty unrelated sessions; emits swarm_members_delta + swarm_board append
        runner.STORE.show_group({
            "session": coord, "title": "Swarm V3",
            "members": [{"name": "alpha", "session": wid}],
            "posts": [
                {"seq": 1, "agent": "coordinator", "text": "post 1"},
                {"seq": 2, "agent": "alpha", "text": "post 2"},
            ],
        })
        self.assertFalse(s_other1.dirty)
        self.assertFalse(s_other2.dirty)
        self.assertFalse(s_coord.dirty)
        self.assertFalse(s_worker.dirty)

        seq2 = runner.EVENTS.seq
        with runner.STORE.lock:
            runner.STORE.emit_swarms(quiet=False)
        evs = runner.EVENTS.since(seq2, 0.05)
        self.assertEqual([e["type"] for e in evs], ["swarm_members_delta", "swarm_board"])
        self.assertEqual(evs[1]["id"], coord)
        self.assertEqual(len(evs[1]["append"]), 1)
        self.assertEqual(evs[1]["append"][0]["seq"], 2)

        # 4) Member change -> show_group() dirties ONLY coord and its workers, NOT unrelated sessions
        runner.STORE.show_group({
            "session": coord, "title": "Swarm V3",
            "members": [{"name": "alpha", "session": wid, "archived": True}],
            "posts": [
                {"seq": 1, "agent": "coordinator", "text": "post 1"},
                {"seq": 2, "agent": "alpha", "text": "post 2"},
            ],
        })
        self.assertTrue(s_coord.dirty)
        self.assertTrue(s_worker.dirty)
        self.assertFalse(s_other1.dirty)
        self.assertFalse(s_other2.dirty)

        # 5) Board truncation/reset -> falls back to full swarm event
        runner.STORE.show_group({
            "session": coord, "title": "Swarm V3",
            "members": [{"name": "alpha", "session": wid, "archived": True}],
            "posts": [{"seq": 1, "agent": "coordinator", "text": "fresh board"}],
        })
        seq3 = runner.EVENTS.seq
        with runner.STORE.lock:
            runner.STORE.emit_swarms(quiet=False)
        reset_evs = runner.EVENTS.since(seq3, 0.05)
        self.assertEqual([e["type"] for e in reset_evs], ["swarm"])
        self.assertEqual(reset_evs[0]["swarm"]["board"][0]["text"], "fresh board")

        # 6) Real HTTP SSE wire test
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("GET", f"/v1/events?since={seq2}&boot={runner.EVENTS.boot}&v=3")
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            received = []
            while len(received) < 3:
                line = resp.readline().decode("utf-8", "replace")
                if line.startswith("data:"):
                    received.append(json.loads(line[5:].strip()))
            self.assertEqual([e["type"] for e in received], ["swarm_members_delta", "swarm_board", "swarm"])
        finally:
            conn.close()

        # 7) A follower ahead of this log (its number is from before a restart) gets a reset, even without a boot:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("GET", f"/v1/events?since={runner.EVENTS.seq + 5000}&boot=&v=3")
            resp = conn.getresponse()
            while not (line := resp.readline().decode("utf-8", "replace")).startswith("data:"):
                pass
            first = json.loads(line[5:].strip())
            self.assertEqual((first["type"], first["boot"]), ("reset", runner.EVENTS.boot))
        finally:
            conn.close()


class CliHintTest(unittest.TestCase):
    def test_strips_agy_hint(self):
        hint = "Run /swarm board (default shortcut alt+s) to open the live board."
        self.assertEqual(runner.strip_cli_hints("Done.\n\n" + hint), "Done.")
        self.assertEqual(runner.strip_cli_hints(hint), "")
        keep = "Run /x (default shortcut a) inline is kept mid-line: no"
        self.assertEqual(runner.strip_cli_hints("say " + keep), "say " + keep)



class InboxSenderTest(unittest.TestCase):
    def test_subagent_report_is_signed_by_its_role(self):
        meta = _pb_bytes(1, _pb_varint(1, 1795916858))
        note = _pb_bytes(2, _pb_bytes(1, "Message from Infra DeepSeek Fixer (self)") + _pb_bytes(10, _pb_bytes(1, "Fixed.")))
        step = _pb_varint(1, 101) + _pb_varint(4, 3) + _pb_bytes(5, meta) + _pb_bytes(114, note)
        items = runner.step_items(3, 101, 3, step)
        self.assertEqual([(i["kind"], i["sender"], i["text"]) for i in items], [("inbox", "Infra DeepSeek Fixer", "Fixed.")])

    def test_agy_schedule_timer_and_cron_are_wakes_while_task_stays_note(self):
        def mk101(title, body, ts=1795916858):
            meta = _pb_bytes(1, _pb_varint(1, ts))
            note = _pb_bytes(2, _pb_bytes(1, title) + _pb_bytes(10, _pb_bytes(1, body)))
            return _pb_varint(1, 101) + _pb_varint(4, 3) + _pb_bytes(5, meta) + _pb_bytes(114, note)

        timer = runner.step_items(4, 101, 3, mk101("1h 30m timer: Timer has expired", "> 08:42 续巡"))
        self.assertEqual([(i["kind"], i.get("source")) for i in timer], [("wake", "timer")])

        cron = runner.step_items(5, 101, 3, mk101("cron (every 15 minutes): Cron trigger #1", "> 巡检"))
        self.assertEqual([(i["kind"], i.get("source")) for i in cron], [("wake", "timer")])

        # A background command mentioning "Cron" in its summary must NOT be misread as a cron timer.
        task = runner.step_items(6, 101, 3, mk101("Check Cron status finished", 'Task id "abc/task-6" finished with result:\n0'))
        self.assertEqual([(i["kind"], i.get("source"), i["text"]) for i in task], [("note", None, "Check Cron status finished")])


class IdleTaskWakeTest(_SwarmdHTTPTestBase):
    def test_agy_background_task_waking_idle_turn_becomes_task_wake(self):
        def mk101(title, body, ts):
            meta = _pb_bytes(1, _pb_varint(1, ts))
            note = _pb_bytes(2, _pb_bytes(1, title) + _pb_bytes(10, _pb_bytes(1, body)))
            return _pb_varint(1, 101) + _pb_varint(4, 3) + _pb_bytes(5, meta) + _pb_bytes(114, note)

        t0 = 1796200000
        # Mid-turn task completion (after a tool step) stays a note; post-reply task completion
        # (after an agent reply) wakes a new turn and becomes kind="wake", source="task".
        s = self._create_cli_session("agy-task-wake", [
            (0, 14, 3, _make_user_step(text="run checks", ts=t0)),
            (1, 132, 3, _make_tool_step(summary="first", ts=t0 + 1)),
            (2, 101, 3, mk101("First check finished", 'Task id "x/task-1" finished with result:\n0', ts=t0 + 2)),
            (3, 15, 3, _make_planner_step(answer="Waiting for the long check.", ts=t0 + 3)),
            (4, 101, 3, mk101("Long check finished", 'Task id "x/task-2" finished with result:\n0', ts=t0 + 600)),
            (5, 15, 3, _make_planner_step(answer="Long check passed.", ts=t0 + 605)),
        ])
        s.apply_db(s.load_db())
        by_id = {it["id"]: it for it in s.db_items}
        self.assertEqual(by_id["s2"]["kind"], "note")
        self.assertEqual((by_id["s4"]["kind"], by_id["s4"].get("source")), ("wake", "task"))



class BoardChangeTest(unittest.TestCase):
    def test_a_full_window_that_slides_is_an_append(self):
        self.assertEqual(runner.board_change(["a", "b", "c"], ["b", "c", "d"]), ("append", 2))
        self.assertEqual(runner.board_change(["a", "b", "c"], ["c", "d", "e"]), ("append", 1))
        self.assertEqual(runner.board_change(["a", "b"], ["a", "b", "c"]), ("append", 2))

    def test_nothing_new_and_real_changes(self):
        self.assertEqual(runner.board_change(["a", "b"], ["a", "b"]), (None, 0))
        self.assertEqual(runner.board_change(["a", "b", "c"], ["b", "c"]), (None, 0))
        self.assertEqual(runner.board_change(["a", "b", "c"], ["b", "x", "d"]), ("reset", 0))
        self.assertEqual(runner.board_change(["a", "b"], ["x", "y"]), ("reset", 0))
        self.assertEqual(runner.board_change(["a"], []), (None, 0))

if __name__ == "__main__":
    unittest.main()


class BoardPostsTest(unittest.TestCase):
    def test_read_board_result_becomes_posts(self):
        out = ("**#102 @rubric-v2**: progress, not stuck: `prompts.py` landed.\n\n"
               "**#103 @coordinator**: @rubric-v2 also count the edit/run cycles.\n\n"
               "**#104 @train-eval**: @coordinator [done] 512 cards assigned, job `psxz`.")
        items = runner.step_items(0, 132, 3, _make_tool_step(
            name="read_board", args={"since": 101}, verb="Read", icon="forum",
            summary="3 messages from board (#102–#104)", command=None, output=out))
        posts = items[0]["tool"]["posts"]
        self.assertEqual([p["seq"] for p in posts], [102, 103, 104])
        self.assertEqual([p["agent"] for p in posts], ["rubric-v2", "coordinator", "train-eval"])
        self.assertEqual([p["done"] for p in posts], [False, False, True])
        self.assertTrue(posts[0]["text"].startswith("progress, not stuck"))

    def test_plain_result_has_no_posts_and_spawn_carries_its_brief(self):
        items = runner.step_items(0, 132, 3, _make_tool_step(
            name="read_board", args={"since": 9}, verb="Read", icon="forum",
            summary="no new messages", command=None, output="No messages since #9."))
        self.assertNotIn("posts", items[0]["tool"])
        items = runner.step_items(1, 132, 3, _make_tool_step(
            name="swarm", args={"action": "add", "name": "parser", "brief": "You own src/parser.rs."},
            verb="Spawned", icon="robot_2", summary="worker @parser", command=None, output="{}"))
        self.assertEqual(items[0]["tool"]["member"], "parser")
        self.assertEqual(items[0]["tool"]["post"], "You own src/parser.rs.")


class ToolDurationTest(unittest.TestCase):
    def test_finished_step_carries_seconds_from_start_to_end(self):
        items = runner.step_items(0, 132, 3, _make_tool_step(
            command="sleep 2", times={6: (1795220142, 300000000), 8: (1795220144, 800000000)}))
        self.assertEqual(items[0]["tool"]["secs"], 2.5)

    def test_step_without_times_has_no_seconds(self):
        items = runner.step_items(0, 132, 3, _make_tool_step(command="true"))
        self.assertNotIn("secs", items[0]["tool"])


class CoordinatorPromptTest(unittest.TestCase):
    def test_old_first_messages_hide_the_prompt(self):
        sent = "/swarm fix the parser\n\n%s\n# Coordinator Mode\n%s" % (runner.COORDINATOR_OPEN, runner.COORDINATOR_CLOSE)
        self.assertEqual(runner.strip_coordinator_prompt(sent), "/swarm fix the parser")
        items = runner.step_items(0, 14, 3, _make_user_step(sent), sid="abc-123")
        self.assertEqual(items[0]["text"], "/swarm fix the parser")
        self.assertEqual(runner.strip_coordinator_prompt("plain <b> text"), "plain <b> text")


class AppPrefsTest(unittest.TestCase):
    def test_prefs_round_trip_and_skip_appearance(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(runner, "APP_PREFS_FILE", os.path.join(d, "p.json")):
            self.assertEqual(runner.app_prefs(), {})
            self.assertEqual(runner.write_app_prefs({"sendAudioAttachment": True, "appearance": "dark"}), {"sendAudioAttachment": True})
            runner.write_app_prefs({"geminiTranscription": False})
            self.assertEqual(runner.app_prefs(), {"sendAudioAttachment": True, "geminiTranscription": False})

    def test_unchanged_or_unknown_prefs_tell_nobody(self):
        """An app sends up what the list lacks and refetches the list on `list`: answering that with `list` loops."""
        with tempfile.TemporaryDirectory() as d, mock.patch.object(runner, "APP_PREFS_FILE", os.path.join(d, "p.json")), \
                mock.patch.object(runner.STORE, "_emit_list_locked") as emit:
            runner.write_app_prefs({"hideThinking": False})
            self.assertEqual(emit.call_count, 1)
            runner.write_app_prefs({"hideThinking": False})
            runner.write_app_prefs({"appearance": "light"})
            self.assertEqual(emit.call_count, 1)
            self.assertEqual(runner.app_prefs(), {"hideThinking": False})


class ControlTest(_SwarmdHTTPTestBase):
    """GET/POST /v1/control: every setting the app offers, for the board's settings tool."""

    def test_list_and_change_each_kind(self):
        runner.STORE.models = [{"id": "m1", "name": "Model One"}, {"id": "m2", "name": "Model Two"}]
        prefs = os.path.join(self.state_dir, "app-prefs.json")
        with mock.patch.object(runner, "APP_PREFS_FILE", prefs), \
                mock.patch.object(runner, "plugins", lambda: [{"name": "user-things", "enabled": True}]), \
                mock.patch.object(runner, "agy_version", lambda: ""), \
                mock.patch.object(runner, "set_plugin") as set_plugin:
            status, _, raw = self.request("GET", "/v1/control")
            self.assertEqual(status, 200)
            body = json.loads(raw)
            rows = {r["key"]: r for r in body["settings"]}
            self.assertEqual(rows["defaultModel"]["options"], ["m1", "m2"])
            self.assertNotIn("appearance", rows)
            self.assertNotIn("hideThinking", rows)
            self.assertNotIn("sections", rows)
            self.assertIs(rows["plugin:user-things"]["value"], True)

            def change(key, value):
                status, _, raw = self.request("POST", "/v1/control", body={"key": key, "value": value})
                return status, json.loads(raw)

            self.assertEqual(change("defaultModel", "m2")[1]["value"], "m2")
            self.assertEqual(runner.STORE.default_model, "m2")
            self.assertEqual(change("defaultModel", "nope")[0], 400)
            self.assertEqual(change("agentMode", "plan")[1]["value"], "plan")
            # Direct /v1/prefs endpoint still syncs app preferences pushed by swarmd.
            seq = runner.EVENTS.seq
            self.assertEqual(runner.write_app_prefs({"hideRevive": True, "textScale": 1.16, "hideThinking": False}),
                             {"hideRevive": True, "textScale": 1.16, "hideThinking": False})
            self.assertIn("list", [e["type"] for e in runner.EVENTS.since(seq, 0.05)])
            listed = json.loads(self.request("GET", "/v1/sessions")[2])
            self.assertNotIn("prefs", listed)
            self.assertEqual(listed["appPrefs"], {"hideRevive": True, "textScale": 1.16, "hideThinking": False})
            # A device's own appearance is not taken or handed back.
            runner.write_app_prefs({"appearance": "dark"})
            self.assertNotIn("appearance", runner.app_prefs())
            self.assertEqual(change("plugin:user-things", False)[0], 200)
            set_plugin.assert_called_once_with("user-things", False)
            self.assertEqual(change("instructions", "Be brief.")[1]["value"], "Be brief.")
            self.assertEqual(change("instructions:gemini", "Gemini brief.")[1]["key"], "instructions:gemini")
            self.assertEqual(change("instructions:agentix", "Shared rules.")[1]["value"], "Shared rules.")
            self.assertEqual(change("instructions:claude", "Claude rules.")[1]["value"], "Claude rules.")
            self.assertEqual(change("instructions:nope", "x")[0], 404)
            self.assertEqual(change("rule:style", "No semicolons.")[1], {"key": "rule:style.md", "group": "Instructions",
                                                                       "label": "Antigravity rule (always_on)", "value": "No semicolons."})
            self.assertEqual(change("rule:style", "")[1]["value"], None)
            self.assertEqual(change("bogus", 1)[0], 404)


class VoiceRecordingBlockTest(unittest.TestCase):
    def test_transcript_hides_the_audio_note(self):
        sent = "修一下 parser\n\n<voice-recording>\n原始录音：\n/x/voice/a.wav\n</voice-recording>"
        self.assertEqual(runner.strip_hidden_blocks(sent), "修一下 parser")
        items = runner.step_items(0, 14, 3, _make_user_step(sent), sid="abc-123")
        self.assertEqual(items[0]["text"], "修一下 parser")
        self.assertEqual(runner.strip_hidden_blocks("plain text"), "plain text")

    def test_sent_at_line(self):
        # 2026-12-01 12:14 UTC is 20:14 in Shanghai
        self.assertEqual(runner.sent_at_block(1796127240), "<sent-at>2026-12-01 20:14 (Asia/Shanghai)</sent-at>")
        both = "hi\n\n<voice-recording>\n/x.wav\n</voice-recording>\n\n" + runner.sent_at_block(0)
        self.assertEqual(runner.strip_hidden_blocks(both), "hi")


class SessionInfoPartsTest(unittest.TestCase):
    """Context and time breakdowns built from agy's metadata (shapes taken from a real conversation)."""

    def test_antigravity_prices_each_display_name_at_its_own_list_price(self):
        """agy reports a display name per call ("Gemini 4 Neon (High)"), and serves Claude too, so a
        conversation that switched model is priced call by call. Gemini caches implicitly: a read is
        0.05x its input price and the write costs nothing extra."""
        c = runner.Cost("gemini-4-neon")
        c.add("Gemini 4 Neon (High)", input=200_000, cache_read=800_000, output=50_000)
        c.add("Claude Opus 5.5", input=100_000, output=10_000)
        got = c.result()
        want = (200_000 * 3 + 800_000 * 0.15 + 50_000 * 15 + 100_000 * 4 + 10_000 * 20) / 1e6
        self.assertAlmostEqual(got["total"], round(want, 6), places=9)
        self.assertEqual(sorted(m["name"] for m in got["models"]), ["Claude Opus 5.5", "Gemini 4 Neon"])
        self.assertFalse(got["estimated"])

    def test_context_splits_messages_and_thinking(self):
        calls = [
            {"stepIndices": [1], "chatModel": {"usage": {"thinkingOutputTokens": "300"}}},
            {"stepIndices": [3], "chatModel": {"usage": {}, "chatStartMetadata": {"contextWindowMetadata": {
                "estimatedTokensUsed": 2200, "maxContextTokens": 512000, "tokenBreakdown": {"groups": [
                    {"name": "System Prompt", "type": "TOKEN_TYPE_SYSTEM_PROMPT", "numTokens": 400},
                    {"name": "Tools", "type": "TOKEN_TYPE_TOOLS", "numTokens": 300},
                    {"name": "Mcp Tools", "type": "TOKEN_TYPE_MCP_TOOLS", "numTokens": 100},
                    {"name": "Subagents", "type": "TOKEN_TYPE_SUBAGENTS", "numTokens": 50},
                    {"name": "Chat Messages", "type": "TOKEN_TYPE_CHAT_MESSAGES", "numTokens": 1350, "children": [
                        {"name": "0: USER_INPUT", "numTokens": 100},
                        {"name": "1: PLANNER_RESPONSE", "numTokens": 500},
                        {"name": "2: GENERIC", "numTokens": 700},
                        {"name": "3: SYSTEM_MESSAGE", "numTokens": 50},
                    ]},
                ]}}}}},
        ]
        c = runner.context_parts(calls)
        self.assertEqual((c["used"], c["max"]), (2200, 512000))
        got = {g["key"]: g["tokens"] for g in c["groups"]}
        self.assertEqual(got, {"system": 400, "tools": 400, "user": 100, "thinking": 300, "replies": 200,
                               "results": 700, "notices": 50, "other": 50})
        self.assertEqual([g["key"] for g in c["groups"]][:2], ["system", "tools"])

    def test_time_splits_model_and_tools(self):
        def step(kind, created, run="a", **md):
            meta = {"createdAt": "2026-11-22T02:46:%06.3fZ" % created, "executionId": run, **md}
            return {"type": "CORTEX_STEP_TYPE_" + kind, "metadata": meta, "plannerResponse": {}}

        model = step("PLANNER_RESPONSE", 0, viewableAt="2026-11-22T02:46:05Z",
                     finishedGeneratingAt="2026-11-22T02:46:20Z", completedAt="2026-11-22T02:46:20Z")
        model["plannerResponse"]["thinkingDuration"] = "12s"
        tools = [step("RUN_COMMAND", 10, source="CORTEX_STEP_SOURCE_MODEL", startedAt="2026-11-22T02:46:20Z",
                      completedAt="2026-11-22T02:46:30Z"),
                 step("VIEW_FILE", 11, source="CORTEX_STEP_SOURCE_MODEL", startedAt="2026-11-22T02:46:25Z",
                      completedAt="2026-11-22T02:46:32Z")]
        late = step("SYSTEM_MESSAGE", 34, completedAt="2026-11-22T02:46:35Z")
        t = runner.time_parts([model] + tools + [late])
        got = {g["key"]: g["seconds"] for g in t["groups"]}
        self.assertEqual(got, {"first_token": 5.0, "thinking": 7.0, "output": 8.0, "tools": 12.0, "other": 3.0})
        self.assertEqual((t["total"], t["runs"]), (35.0, 1))

    def test_time_leaves_out_idle_waits_and_runless_notices(self):
        def at(sec):
            return "2026-11-22T%02d:%02d:%06.3fZ" % (sec // 3600, sec % 3600 // 60, sec % 60)

        def step(kind, start, end, run="a", tool=None, **md):
            meta = {"createdAt": at(start), "completedAt": at(end), "executionId": run, **md}
            if tool:
                meta.update(source="CORTEX_STEP_SOURCE_MODEL", startedAt=at(start), toolCall={"name": tool})
            return {"type": "CORTEX_STEP_TYPE_" + kind, "metadata": meta, "plannerResponse": {}}

        def model(start, end, run="a"):
            return step("PLANNER_RESPONSE", start, end, run, viewableAt=at(start + 2), finishedGeneratingAt=at(end))

        steps = [
            model(0, 10),                                       # 2 s first token, 8 s writing
            step("RUN_COMMAND", 10, 20, tool="run_command"),     # 10 s tool
            model(22, 30),                                      # 2 s pause, then 2 + 6
            step("GENERIC", 30, 30 + 5 * 3600, tool="swarm_wait"),  # five hours on the board: no work
            model(5 * 3600 + 1, 5 * 3600 + 11),                 # 2 + 8
            step("ERROR_MESSAGE", 5 * 3600 + 71, 5 * 3600 + 71),  # a failed call and its backoff: 60 s retry
            model(5 * 3600 + 72, 5 * 3600 + 82),                # 1 s pause, 2 + 8
            model(9 * 3600, 9 * 3600 + 10),                     # four idle hours inside the run, then 2 + 8
            step("ERROR_MESSAGE", 1000, 1000, run=""),          # agy notices with no run span days
            step("ERROR_MESSAGE", 3 * 86400, 3 * 86400, run=""),
            model(20 * 3600, 20 * 3600 + 10, run="b"),          # a second run: 2 + 8
        ]
        t = runner.time_parts(steps)
        got = {g["key"]: g["seconds"] for g in t["groups"]}
        self.assertEqual(got, {"first_token": 12.0, "output": 46.0, "tools": 10.0, "retries": 60.0, "other": 3.0})
        self.assertEqual((t["total"], t["runs"]), (131.0, 2))


class TelemetryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = runner.TELEMETRY
        runner.TELEMETRY = runner.Telemetry(os.path.join(self.tmp.name, "telemetry.db"))

    def tearDown(self):
        runner.TELEMETRY = self.saved
        self.tmp.cleanup()

    def test_record_query_and_summary(self):
        t = runner.TELEMETRY
        t.record("open", session="abc", ms=120, src="runner", cached=False)
        t.record("open", session="abc", ms=480, src="runner")
        t.record("prompt", session="abc", ms=5000, stop="end_turn")
        rows = t.query({"kind": ["open"]})
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["src"], "runner")
        kinds = {(k["src"], k["kind"]): k for k in t.summary(1)["kinds"]}
        self.assertEqual(kinds[("runner", "open")]["count"], 2)
        self.assertEqual(kinds[("runner", "open")]["max"], 480)
        self.assertEqual(kinds[("runner", "prompt")]["p50"], 5000)

    def test_agy_log_keeps_failures_and_folds_repeats(self):
        follower = runner.AgyLog()
        lines = [
            "I1121 13:47:22.235494  230344 runner.go:956] Monitor sir FINISHED: triggered=false, reason=\"fine\", duration=1s",
            "I1121 13:47:22.238405  230265 llm_monitor.go:689] LLM_MONITOR_LLM_CALL_TIMEOUT",
            "I1121 13:47:23.1  1 run.go:317] Run: attempt 1 failed (stream reading error: context canceled by user), retrying in 4s",
            "I1121 13:47:24.1  1 run.go:317] Run: attempt 2 failed (stream reading error: context canceled by user), retrying in 4s",
            "W1121 13:34:48.675451  216240 session_handlers.go:539] Timeout waiting for history stream for session "
            "c9bc6376-8059-4360-9bc3-8ddc603632d7",
            "I1121 13:47:25.1  1 server.go:10] ordinary line",
        ]
        for line in lines:
            follower._line(line)
        rows = runner.TELEMETRY.query({"kind": ["agy_log"]})
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["session"] if rows[0]["level"] == "W" else
                         next(r for r in rows if r["level"] == "W")["session"], "c9bc6376-8059-4360-9bc3-8ddc603632d7")
        for key in follower.seen:
            follower.seen[key][0] -= 120
        follower._flush_repeats()
        repeat = runner.TELEMETRY.query({"kind": ["agy_log_repeat"]})
        self.assertEqual([r["count"] for r in repeat], [1])


class AgyUpdateIdleTest(unittest.TestCase):
    def test_idle_only_when_nothing_works_queues_or_changed_recently(self):
        from types import SimpleNamespace as NS
        store = object.__new__(runner.Store)
        old = runner.now() - 3600
        store.sessions = {"a": NS(working=False, pending=[], updated=old)}
        self.assertTrue(store.idle_for(600))
        store.sessions["b"] = NS(working=False, pending=[], updated=runner.now() - 60)
        self.assertFalse(store.idle_for(600))
        store.sessions["b"] = NS(working=True, pending=[], updated=old)
        self.assertFalse(store.idle_for(600))
        store.sessions["b"] = NS(working=False, pending=[{"text": "hi"}], updated=old)
        self.assertFalse(store.idle_for(600))


class ReleaseIdleTest(unittest.TestCase):
    """A conversation idle for RELEASE_IDLE is closed in its host; one with anything alive in it stays."""

    class Host:
        def __init__(self, adopted=()):
            import threading
            self.lock = threading.Lock()
            self.ready = threading.Event()
            self.ready.set()
            self.stopped = False
            self.started = 0.0
            self.adopted = {sid: {} for sid in adopted}
            self.calls = []

        def call(self, method, params, timeout=None, ready=True):
            self.calls.append((method, params["sessionId"]))
            return {}

    class Conv:
        def __init__(self, sid, host, source="claude", age=3600, **kw):
            self.id, self.source, self.host = sid, source, host
            self.loaded = kw.pop("loaded", True)
            self.releasing = self.loading = False
            self.turn = self.inflight = self.running = None
            self.queue = []
            self.working = False
            self.pending = []
            self.question = None
            self.updated = self.used = runner.now() - age
            self.background_tasks = []
            self.subagents_live = 0
            self.alarm_due = 0
            self.db_items = []
            self._items = []
            self.__dict__.update(kw)

        def _host_acp(self):
            return self.host

        def items(self):
            return self._items

    def store(self, *convs):
        import threading
        st = object.__new__(runner.Store)
        st.lock = threading.RLock()
        st.archive_pending = set()
        st.sessions = {c.id: c for c in convs}
        return st

    def test_idle_conversations_are_closed_and_marked_unloaded(self):
        host = self.Host(adopted=["b"])
        a = self.Conv("a", host)
        b = self.Conv("b", host, loaded=False)  # loaded by the host before this runner started
        recent = self.Conv("c", host, age=60)
        st = self.store(a, b, recent)
        with mock.patch.object(runner.TELEMETRY, "record"), mock.patch.object(runner, "log"):
            self.assertEqual(st.release_idle(), 2)
        self.assertEqual(sorted(host.calls), [("session/close", "a"), ("session/close", "b")])
        self.assertFalse(a.loaded)
        self.assertEqual(host.adopted, {})
        self.assertTrue(recent.loaded)

    def test_anything_alive_in_the_process_keeps_it(self):
        host = self.Host()
        t = runner.now()
        kept = [
            self.Conv("turn", host, turn="p1"),
            self.Conv("queued", host, pending=[{"text": "hi"}]),
            self.Conv("asking", host, question={"id": 1}),
            self.Conv("bg", host, background_tasks=[{"id": "t1"}]),
            self.Conv("subagent", host, subagents_live=1),
            self.Conv("alarm", host, source="cli", alarm_due=t + 600),
            self.Conv("cron", host, _items=[{"kind": "tool", "id": "s1", "tool": {"name": "CronCreate", "status": "done"}}]),
            self.Conv("used", host, used=t - 30),
        ]
        st = self.store(*kept)
        with mock.patch.object(runner.TELEMETRY, "record"), mock.patch.object(runner, "log"):
            self.assertEqual(st.release_idle(), 0)
        self.assertEqual(host.calls, [])

    def test_a_grown_agy_host_restarts_only_when_nothing_lives_in_it(self):
        host = self.Host()
        host.pid, host.cwd = 4242, "/tmp/f"
        host.restarted = 0
        host.restart = lambda: setattr(host, "restarted", host.restarted + 1)
        idle = self.Conv("a", host, source="cli")
        busy = self.Conv("b", host, source="cli", turn="p1")
        pool = object.__new__(runner.AcpPool)
        pool.by_folder = {"/tmp/f": host}
        cron = self.Conv("c", host, source="cli", alarm_due=float("inf"))
        for convs, size, want in (([idle, busy], 4 << 30, 0), ([idle], 512 << 20, 0), ([idle, cron], 4 << 30, 1)):
            pool.recycled = {}
            st = self.store(*convs)
            st._folder_sessions = lambda folder, convs=convs: convs
            with mock.patch.object(runner, "STORE", st), mock.patch.object(runner, "process_footprint", return_value=size), \
                    mock.patch.object(runner.TELEMETRY, "record"), mock.patch.object(runner, "log"):
                host.restarted = 0
                pool._recycle()
            self.assertEqual(host.restarted, want, (len(convs), size))
        with mock.patch.object(runner, "STORE", st), mock.patch.object(runner, "process_footprint", return_value=4 << 30), \
                mock.patch.object(runner.TELEMETRY, "record"), mock.patch.object(runner, "log"):
            pool._recycle()  # restarted a moment ago: not again for RECYCLE_EVERY
        self.assertEqual(host.restarted, 1)

    def test_a_deleted_cron_lets_it_go(self):
        items = [{"kind": "tool", "id": "s1", "tool": {"name": "CronCreate", "status": "done"}},
                 {"kind": "tool", "id": "s2", "tool": {"name": "CronDelete", "status": "done"}}]
        self.assertFalse(runner.claude_cron_armed(items))
        self.assertTrue(runner.claude_cron_armed(items[:1]))


class StreamTailTest(unittest.TestCase):
    def test_tail_goes_once_a_reply_lands_after_agy_clears_old_steps(self):
        # agy marks a long conversation's old prefix CLEARED (status 5). The streamed tail used to wait
        # for the count of finished replies to pass the count it saw when it started; clearing made the
        # count drop, so an old thought stayed at the bottom of every later turn (the Work chat).
        tmp = tempfile.TemporaryDirectory()
        saved = runner.DIRS
        runner.DIRS = {"cli": tmp.name, "app": tmp.name}
        try:
            path = os.path.join(tmp.name, "conversations", "abc.db")
            old = [(i * 2, 14, 3, _make_user_step("q%d" % i)) for i in range(5)] + \
                  [(i * 2 + 1, 15, 3, _make_planner_step(answer="a%d" % i)) for i in range(5)]
            _write_db(path, old + [(10, 14, 3, _make_user_step("new question"))])
            s = runner.Session("abc", "cli")
            s.read_db()
            s.turn = True
            s.chunk("thought", "Observing that late-night work undermines productivity.")
            self.assertEqual([t["kind"] for t in s.items() if t.get("live")], ["thought"])
            con = sqlite3.connect(path)
            con.execute("update steps set status = 5 where idx < 8")
            con.commit()
            con.close()
            _write_db(path, [(11, 15, 3, _make_planner_step(thought="Thinking", answer="Here you go."))])
            st = os.stat(path)
            os.utime(path, (st.st_atime, st.st_mtime + 5))
            self.assertTrue(s.read_db())
            items = s.items()
            self.assertEqual([t for t in items if t.get("live")], [])
            self.assertIn("s11a", [t["id"] for t in items])
            self.assertIn("s1a", [t["id"] for t in items])  # cleared replies are still finished replies
        finally:
            runner.DIRS = saved
            tmp.cleanup()


class LoadOutsideLockTest(unittest.TestCase):
    def test_a_plan_read_before_another_read_is_dropped(self):
        # The pump parses a file without the store lock (load_db) and takes it under the lock (apply_db).
        # A request that read the file in between already holds that state: the older plan must not win.
        tmp = tempfile.TemporaryDirectory()
        saved = runner.DIRS
        runner.DIRS = {"cli": tmp.name, "app": tmp.name}
        try:
            path = os.path.join(tmp.name, "conversations", "abc.db")
            _write_db(path, [(0, 14, 3, _make_user_step("hi"))])
            s = runner.Session("abc", "cli")
            plan = s.load_db()
            self.assertEqual(s.db_items, [])  # loading changes nothing yet
            stale = s.load_db()
            self.assertTrue(s.apply_db(plan))
            self.assertTrue(s.dirty)
            self.assertEqual([i["text"] for i in s.db_items], ["hi"])
            self.assertFalse(s.apply_db(stale))
            self.assertIsNone(s.load_db())  # nothing new on disk
            _write_db(path, [(1, 15, 3, _make_planner_step(answer="hello"))])
            st = os.stat(path)
            os.utime(path, (st.st_atime, st.st_mtime + 5))
            plan = s.load_db()
            self.assertTrue(s.read_db())  # a request read it first
            self.assertFalse(s.apply_db(plan))
            self.assertEqual([i["text"] for i in s.db_items], ["hi", "hello"])
        finally:
            runner.DIRS = saved
            tmp.cleanup()


class RunErrorTest(unittest.TestCase):
    def test_new_error_step_is_recorded_and_read(self):
        tmp = tempfile.TemporaryDirectory()
        saved = (runner.TELEMETRY, runner.DIRS)
        runner.TELEMETRY = runner.Telemetry(os.path.join(tmp.name, "t.db"))
        runner.DIRS = {"cli": tmp.name, "app": tmp.name}
        try:
            path = os.path.join(tmp.name, "conversations", "abc.db")
            _write_db(path, [(0, 14, 3, _make_user_step("hi"))])
            s = runner.Session("abc", "cli")
            self.assertTrue(s.read_db())
            error = _pb_varint(1, 17) + _pb_varint(4, 3) + _pb_bytes(9, "The stream was interrupted. Please continue.")
            _write_db(path, [(1, 17, 3, error)])
            st = os.stat(path)
            os.utime(path, (st.st_atime, st.st_mtime + 5))
            self.assertTrue(s.read_db())
            self.assertIn(1, s.steps)
            rows = runner.TELEMETRY.query({"kind": ["run_error"]})
            self.assertEqual(len(rows), 1)
            self.assertTrue(rows[0]["interrupted"])
        finally:
            runner.TELEMETRY, runner.DIRS = saved
            tmp.cleanup()

    def test_reply_that_ends_a_coordinator_turn_stops_speaking(self):
        # A coordinator's prompt stays open while its swarm runs, and its reply is followed by no tool
        # call: once the text stops coming the avatar stops speaking and the turn counts as answered.
        s = runner.Session("abc", "cli")
        s.read_db = lambda: False
        s.turn = True
        s.last_step = (15, 3, None)
        s.updated = runner.now() - 60
        s.chunk("agent", "Done, here is the summary.")
        self.assertEqual(s.pose, "speaking")
        self.assertTrue(s.busy)
        s.tail[-1]["ts"] -= runner.STREAM_QUIET + 1
        self.assertTrue(s.tail_open)
        self.assertFalse(s.busy)
        self.assertEqual(s.pose, "idle")

    def test_stop_before_first_token_ends_working_at_once(self):
        # Stopped before the first token: your message is still the last step, and it no longer
        # counts as waiting for an answer.
        s = runner.Session("abc", "cli")
        s.read_db = lambda: False
        s.last_send = runner.now() - 5
        s.last_step = (14, 3, None)
        s.updated = runner.now() - 2
        self.assertTrue(s.busy)
        s.stopped_at = runner.now()
        self.assertFalse(s.busy)
        s.last_step = (101, 3, None)  # the context agy writes after the message
        self.assertFalse(s.busy)
        s.last_send = runner.now() + 1  # a new message after the stop works again
        self.assertTrue(s.busy)

    def test_armed_schedule_parks_the_avatar(self):
        t = runner.now()
        once = lambda ts, secs: {"ts": ts, "tool": {"name": "schedule", "args": '{\n "DurationSeconds": %d,\n "Prompt": "22:15 巡检' % secs}}
        self.assertAlmostEqual(runner.alarm_due(once(t - 60, 1200)), t + 1140)
        self.assertEqual(runner.alarm_due(once(t - 3600, 60)), 0)  # long overdue: will not fire
        self.assertEqual(runner.alarm_due({"ts": t, "tool": {"args": '{\n "CronExpression": "0 * * * *"'}}), float("inf"))
        self.assertEqual(runner.alarm_due({"ts": t, "tool": {}}), 0)
        s = runner.Session("abc", "cli")
        s.last_step = (15, 3, None)
        s.updated = t - 60
        self.assertEqual(s.pose, "idle")
        s.alarm_due = t + 600
        self.assertEqual(s.pose, "parked")
        self.assertFalse(s.busy)

    def test_armed_schedules_since_agy_started(self):
        t = runner.now()
        sched = lambda ts, args, status="running": {"kind": "tool", "ts": ts, "tool": {"name": "schedule", "status": status, "args": args}}
        cron = '{\n "CronExpression": "*/15 * * * *",\n "IsDaemon": true,\n "Prompt": "巡检"'
        items = [
            sched(t - 7200, '{\n "CronExpression": "0 * * * *"'),  # before this agy started: already gone
            sched(t - 1800, cron),
            {"kind": "agent", "ts": t - 1700, "text": "ok"},
            sched(t - 1200, '{\n "DurationSeconds": "3600",\n "Prompt": "check"'),  # 40 minutes left
            sched(t - 1200, '{\n "DurationSeconds": 600,\n "Prompt": "fired"'),  # fired already
            sched(t - 600, '{\n "CronExpression": "0 9 * * *"', status="done"),  # ended
            sched(t - 60, cron),  # the same cron again
        ]
        armed = runner.armed_schedules(items, t - 3600, t)
        self.assertEqual([a for a, _ in armed], ['{\n "DurationSeconds": "3600",\n "Prompt": "check"', cron])
        self.assertAlmostEqual(armed[0][1], 2400, delta=1)
        self.assertIsNone(armed[1][1])
        self.assertEqual(runner.armed_schedules(items, t, t), [])
        # agy marks them done as it shuts down
        gone = [dict(it, tool=dict(it["tool"], status="done")) if it.get("tool") else it for it in items]
        self.assertEqual(runner.armed_schedules(gone, t - 3600, t), [])
        self.assertEqual(len(runner.armed_schedules(gone, t - 3600, t, ended=True)), 3)  # with the ended cron

    def test_error_the_model_retried_past_is_hidden(self):
        tmp = tempfile.TemporaryDirectory()
        saved = runner.DIRS
        runner.DIRS = {"cli": tmp.name, "app": tmp.name}
        try:
            path = os.path.join(tmp.name, "conversations", "abc.db")
            error = _pb_bytes(24, _pb_bytes(3, _pb_bytes(2, "API error (attempt 1): request failed: EOF")))
            _write_db(path, [(0, 14, 3, _make_user_step("hi")), (1, 17, 3, error)])
            s = runner.Session("abc", "cli")
            self.assertTrue(s.read_db())
            self.assertEqual([it["kind"] for it in s.db_items if it["kind"] == "error"], ["error"])
            _write_db(path, [(2, 15, 3, b"")])
            st = os.stat(path)
            os.utime(path, (st.st_atime, st.st_mtime + 5))
            self.assertTrue(s.read_db())
            self.assertEqual([it for it in s.db_items if it["kind"] == "error"], [])
        finally:
            runner.DIRS = saved
            tmp.cleanup()

    def test_every_attempt_before_a_retry_that_answered_is_hidden(self):
        # app-bugs#178: the upstream failed twice in a row (attempt 1, attempt 2), then answered with NO_REPLY.
        tmp = tempfile.TemporaryDirectory()
        saved = runner.DIRS
        runner.DIRS = {"cli": tmp.name, "app": tmp.name}
        try:
            path = os.path.join(tmp.name, "conversations", "abc.db")
            _write_db(path, [(0, 14, 3, _make_user_step("hi")),
                             (1, 17, 3, _make_error_step("API error (attempt 1): EOF")),
                             (2, 17, 3, _make_error_step("API error (attempt 2): EOF")),
                             (3, 15, 3, _make_planner_step(answer="NO_REPLY"))])
            s = runner.Session("abc", "cli")
            self.assertTrue(s.read_db())
            self.assertEqual(s.retried_steps, {1, 2})
            self.assertEqual([it for it in s.db_items if it["kind"] == "error"], [])
        finally:
            runner.DIRS = saved
            tmp.cleanup()

    def test_retried_errors_stop_at_the_turn_boundary(self):
        def steps(*kinds):
            return {i: ((k, 3, 0), []) for i, k in enumerate(kinds)}
        self.assertEqual(runner.retried_errors(steps(14, 17, 17, 15, 132, 15)), {1, 2})
        self.assertEqual(runner.retried_errors(steps(14, 17, 132, 15)), {1})
        # an error the turn stopped on stays, even when a later turn (his message, a timer) answers
        self.assertEqual(runner.retried_errors(steps(14, 15, 17, 14, 15)), set())
        self.assertEqual(runner.retried_errors(steps(101, 17, 101, 17, 101, 15)), set())
        self.assertEqual(runner.retried_errors(steps(14, 17, 17)), set())


# requestedSchema exactly as agy 1.5.13 sent it for a two-question ask_question call.
ASK_SCHEMA = {"type": "object", "properties": {
    "q1": {"type": "string", "title": "Which color do you prefer?",
           "oneOf": [{"const": "1", "title": "(Recommended) red"}, {"const": "2", "title": "blue"}]},
    "q1_other": {"type": "string", "title": "Other", "description": "Optional free-form answer to: Which color do you prefer?"},
    "q2": {"type": "array", "title": "Which fruits do you like?",
           "items": {"anyOf": [{"const": "1", "title": "apple"}, {"const": "2", "title": "pear"}, {"const": "3", "title": "plum"}]}},
    "q2_other": {"type": "string", "title": "Other", "description": "Optional free-form answer to: Which fruits do you like?"},
}}


class AskQuestionTest(_SwarmdHTTPTestBase):
    def _ask(self, sid):
        out = {}
        t = threading.Thread(target=lambda: out.update(r=runner.STORE.on_request("elicitation/create", {
            "sessionId": sid, "toolCallId": "call_1", "mode": "form",
            "message": "The agent has 2 questions.", "requestedSchema": ASK_SCHEMA})), daemon=True)
        t.start()
        s = runner.STORE.get(sid, "cli")
        for _ in range(100):
            if s.question:
                break
            time.sleep(0.01)
        return t, out, s

    def test_form_questions(self):
        qs = runner.form_questions(ASK_SCHEMA)
        self.assertEqual([q["key"] for q in qs], ["q1", "q2"])
        self.assertEqual(qs[0]["options"][0], {"id": "1", "name": "red", "recommended": True})
        self.assertFalse(qs[0]["multi"])
        self.assertTrue(qs[1]["multi"])
        self.assertEqual(qs[1]["other"], "q2_other")
        self.assertEqual([o["name"] for o in qs[1]["options"]], ["apple", "pear", "plum"])

    def test_answer_through_http(self):
        sid = "cli-ask"
        self._create_cli_session(sid, [(1, 14, 3, _make_user_step(text="hi"))])
        t, out, s = self._ask(sid)
        code, _, body = self.request("GET", f"/v1/sessions/{sid}")
        q = json.loads(body)["session"]["question"]
        self.assertEqual(len(q["questions"]), 2)
        self.assertTrue(json.loads(body)["session"]["waiting_on_you"])
        code, _, _ = self.request("POST", f"/v1/requests/{q['id']}", body={
            "answers": {"q1": "2", "q1_other": "", "q2": ["1", "3"], "q2_other": "kiwi", "junk": "x"}})
        self.assertEqual(code, 200)
        t.join(2)
        self.assertEqual(out["r"], {"action": "accept", "content": {"q1": "2", "q2": ["1", "3"], "q2_other": "kiwi"}})
        self.assertIsNone(s.question)

    def test_typed_message_answers_instead_of_steering(self):
        sid = "cli-ask-typed"
        self._create_cli_session(sid, [(1, 14, 3, _make_user_step(text="hi"))])
        t, out, s = self._ask(sid)
        code, _, body = self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "just ask me in text"})
        self.assertEqual(code, 202)
        self.assertIsNone(json.loads(body)["item"])
        t.join(2)
        self.assertEqual(out["r"], {"action": "accept", "content": {"q1_other": "just ask me in text"}})
        self.assertFalse(any(m == "session/cancel" for m, _ in self.acp_notifies))
        self.assertFalse(any(m == "session/prompt" for m, _ in self.acp_calls))

    def test_stop_cancels_question(self):
        sid = "cli-ask-stop"
        self._create_cli_session(sid, [(1, 14, 3, _make_user_step(text="hi"))])
        t, out, s = self._ask(sid)
        code, _, _ = self.request("POST", f"/v1/sessions/{sid}/cancel")
        self.assertEqual(code, 200)
        t.join(2)
        self.assertEqual(out["r"], {"action": "cancel"})
        self.assertIsNone(s.question)

    def test_stop_while_agy_starts_drops_the_message(self):
        sid = "cli-stop-starting"
        self._create_cli_session(sid, [(1, 14, 3, _make_user_step(text="hi"))])
        s = runner.STORE.sessions[sid]
        item = {"id": "live-x", "kind": "user", "text": "go", "ts": runner.now(), "live": True}
        s.sent[item["id"]] = [{"type": "text", "text": "go"}]
        s.pending.append(item)
        s.loaded = True
        s.stopped_at = runner.now() + 0.01
        runner.STORE._prompt(s, [item])
        self.assertFalse(any(m == "session/prompt" for m, _ in self.acp_calls))
        self.assertNotIn(item, s.pending)
        self.assertFalse(s.turn)

    def test_prompt_to_a_conversation_its_process_dropped_loads_it_again(self):
        # A host started before it tracked session/close reported a released conversation as loaded.
        sid = "cli-dropped"
        self._create_cli_session(sid, [(1, 14, 3, _make_user_step(text="hi"))])
        s = runner.STORE.sessions[sid]
        s.loaded = True
        item = {"id": "live-y", "kind": "user", "text": "go", "ts": runner.now(), "live": True}
        s.sent[item["id"]] = [{"type": "text", "text": "go"}]
        s.pending.append(item)
        plain = self.fake_acp.call
        dropped = [True]

        def call(method, params, timeout=600, ready=True):
            if method == "session/prompt" and dropped[0]:
                dropped[0] = False
                self.acp_calls.append((method, params))
                raise runner.AcpError("Resource not found")
            return plain(method, params, timeout, ready)

        self.fake_acp.call = call
        with mock.patch.object(runner, "log"):
            runner.STORE._prompt(s, [item])
        self.assertEqual([m for m, _ in self.acp_calls], ["session/prompt", "session/load", "session/prompt"])
        self.assertFalse(any(p.get("kind") == "error" for p in s.pending))
        self.assertTrue(s.loaded)

    def test_a_no_reply_the_model_runs_on_past_is_cut_off_and_stays_silent(self):
        # app-bugs#167: a long-context silent turn went on after NO_REPLY inventing board input, up to 262K tokens.
        sid = "cli-runaway"
        self._create_cli_session(sid, [(1, 14, 3, _make_user_step(text="hi"))])
        s = runner.STORE.sessions[sid]
        s.loaded = True
        item = {"id": "live-r", "kind": "user", "text": "New posts for you on the board", "ts": runner.now(), "live": True}
        s.sent[item["id"]] = [{"type": "text", "text": item["text"]}]
        s.pending.append(item)
        cancelled = threading.Event()
        self.fake_acp.notify = lambda method, params: (self.acp_notifies.append((method, params)), cancelled.set())

        def call(method, params, timeout=600, ready=True):
            self.acp_calls.append((method, params))
            if method != "session/prompt":
                return {}
            for text in ["NO_REPLY", "CP\n<USER_REQUEST>\nNew posts for you on the board, x.", " more " * 50]:
                runner.STORE.on_notify("session/update", {"sessionId": sid, "update": {
                    "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}}})
            self.assertTrue(cancelled.wait(2))
            for _ in range(3):  # what streams in before the cancel lands
                runner.STORE.on_notify("session/update", {"sessionId": sid, "update": {
                    "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "<USER_REQUEST> again"}}})
            return {"stopReason": "cancelled"}

        self.fake_acp.call = call
        with mock.patch.object(runner, "log"):
            runner.STORE._prompt(s, [item])
        self.assertEqual([m for m, _ in self.acp_notifies], ["session/cancel"])  # once
        self.assertEqual([it["text"] for it in s.tail if it["kind"] == "agent"], ["NO_REPLY"])
        self.assertFalse(any(p.get("kind") == "error" for p in s.pending))  # a silent end: nothing retried
        self.assertFalse(s.turn)
        # The next message streams as usual.
        runner.STORE.on_notify("session/update", {"sessionId": sid, "update": {"sessionUpdate": "tool_call", "toolCallId": "t"}})
        runner.STORE.on_notify("session/update", {"sessionId": sid, "update": {
            "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Done: " + "x" * 100}}})
        self.assertEqual(s.tail[-1]["text"], "Done: " + "x" * 100)
        self.assertEqual(len(self.acp_notifies), 1)

    def test_a_runaway_no_reply_is_told_from_a_plain_one(self):
        runaway = runner.no_reply_runaway
        for text in ["NO_REPLY", "`NO_REPLY`", "**NO_REPLY**", "NO_REPLY\n", "NO_REPLY (waiting on @parser)", "NO_REPLYCP", "Done. NO_REPLY <USER_REQUEST>"]:
            self.assertFalse(runaway(text), text)
        for text in ["NO_REPLYCP\n<USER_REQUEST>", "NO_REPLY\n<ADDITIONAL_METADATA>", "NO_REPLY New posts for you on the board, x",
                     "NO_REPLYCP and then it goes on", "NO_REPLY\n\n" + "Something else entirely, said at length. " * 2]:
            self.assertTrue(runaway(text), text)
        self.assertEqual(runner.strip_no_reply_lines("NO_REPLYCP\n<USER_REQUEST>\n" + "x" * 200000), "NO_REPLY")
        self.assertEqual(runner.strip_no_reply_lines("NO_REPLY"), "NO_REPLY")

    def test_swarmd_archived_conversations_are_archived_again_in_one_write(self):
        # app-bugs#172: a rebuilt disk brought archived conversations back unarchived and pinned.
        for sid in ("ghost-1", "ghost-2", "live-1"):
            self._create_cli_session(sid, [(1, 14, 3, _make_user_step(text="hi"))])
        runner.STORE.org["sessions"]["ghost-1"] = {"pinned": 1796000000}
        runner.STORE.sessions["live-1"].turn = True
        with mock.patch.object(runner.r2state, "save_org") as pushed, mock.patch.object(runner, "log"):
            code, _, body = self.request("POST", "/v1/archived", body={"sessions": ["ghost-1", "ghost-2", "live-1", "gone"]})
            self.assertEqual((code, json.loads(body)["archived"]), (200, 2))
            self.assertEqual(pushed.call_count, 1)
            self.assertEqual(runner.STORE.archive_known(["ghost-1", "ghost-2"]), 0)  # already archived: no write
            self.assertEqual(pushed.call_count, 1)
        self.assertTrue(runner.STORE.sessions["ghost-1"].archived)
        self.assertNotIn("pinned", runner.STORE.org["sessions"]["ghost-1"])
        self.assertTrue(runner.STORE.sessions["ghost-2"].archived)
        self.assertFalse(runner.STORE.sessions["live-1"].archived)  # mid-turn: left alone

    def test_r2s_organization_replaces_what_restored_conversations_brought(self):
        self._create_cli_session("old-pin", [(1, 14, 3, _make_user_step(text="hi"))])
        runner.STORE.org["sessions"]["old-pin"] = {"pinned": 1796000000}
        runner.STORE.restore_org({"sections": ["Work"], "sessions": {"old-pin": {"archived": True}}})
        self.assertTrue(runner.STORE.sessions["old-pin"].archived)
        self.assertEqual(runner.STORE.org["sections"], ["Work"])
        with open(runner.ORGANIZE) as f:
            self.assertEqual(json.load(f)["sessions"], {"old-pin": {"archived": True}})

    def test_a_conversation_whose_folder_is_gone_is_served_with_the_workspace_ones(self):
        self._create_cli_session("old-folder", [(1, 14, 3, _make_user_step(text="hi"))])
        s = runner.STORE.sessions["old-folder"]
        s.cwd = os.path.join(self.tmp.name, "Projects", "infra")  # not there
        self.assertEqual(runner.STORE.acp_folder("old-folder"), runner.DEFAULT_WORKSPACE)
        s.cwd = self.tmp.name
        self.assertEqual(runner.STORE.acp_folder("old-folder"), self.tmp.name)

    def test_decline(self):
        sid = "cli-ask-decline"
        self._create_cli_session(sid, [(1, 14, 3, _make_user_step(text="hi"))])
        t, out, s = self._ask(sid)
        self.request("POST", f"/v1/requests/{s.question['id']}", body={"decline": True})
        t.join(2)
        self.assertEqual(out["r"], {"action": "decline"})

    def _ask_schema(self, sid, schema, message="Need input"):
        out = {}
        t = threading.Thread(target=lambda: out.update(r=runner.STORE.on_request("elicitation/create", {
            "sessionId": sid, "toolCallId": "call_1", "mode": "form",
            "message": message, "requestedSchema": schema})), daemon=True)
        t.start()
        s = runner.STORE.get(sid, "cli")
        for _ in range(100):
            if s.question:
                break
            time.sleep(0.01)
        return t, out, s

    def test_typed_message_declines_pure_enum_question_and_sends_normally(self):
        # app-bugs#64: Claude Code's refusal_fallback_prompt has only a fixed-enum `choice` field
        # (no free-text `other` field). Typing ordinary chat text must decline the stale prompt and
        # deliver the message into the next turn instead of swallowing it as `{"choice": text}`.
        refusal_schema = {"type": "object", "properties": {
            "choice": {"type": "string", "oneOf": [
                {"const": "retry_fallback", "title": "Retry with claude-opus-5"},
                {"const": "cancelled", "title": "Keep the refusal"},
            ]},
        }}
        sid = "cli-refusal-enum-send"
        self._create_cli_session(sid, [(1, 14, 3, _make_user_step(text="hi"))])
        s = runner.STORE.sessions[sid]
        s.loaded = True

        elicit_out = {}
        turn1_started = threading.Event()
        turn2_prompts = []

        def fake_call(method, params, timeout=600, ready=True):
            self.acp_calls.append((method, params))
            if method == "session/prompt":
                if not turn1_started.is_set():
                    turn1_started.set()
                    elicit_out["r"] = runner.STORE.on_request("elicitation/create", {
                        "sessionId": sid, "mode": "form",
                        "message": "claude-sonnet-5-5 declined this request (frontier_llm). Retry with claude-opus-5?",
                        "requestedSchema": refusal_schema,
                    })
                    return {"stopReason": "refusal"}
                turn2_prompts.append(params["prompt"])
                return {"stopReason": "end_turn"}
            return {}

        self.fake_acp.call = fake_call

        # Turn 1 triggers the refusal-fallback prompt and blocks on it.
        code, _, _ = self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "first turn"})
        self.assertEqual(code, 202)
        for _ in range(200):
            if s.question:
                break
            time.sleep(0.01)
        self.assertIsNotNone(s.question)

        # User types an ordinary message ("继续") instead of clicking an option.
        code, _, body = self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "继续"})
        self.assertEqual(code, 202)
        sent_item = json.loads(body)["item"]
        self.assertIsNotNone(sent_item)
        self.assertEqual(sent_item["text"], "继续")

        for _ in range(200):
            if turn2_prompts and "r" in elicit_out:
                break
            time.sleep(0.01)
        self.assertEqual(elicit_out.get("r"), {"action": "decline"})
        self.assertIsNone(s.question)
        self.assertEqual(len(turn2_prompts), 1)
        self.assertIn("继续", turn2_prompts[0][0]["text"])

    def test_typed_message_matching_enum_option_answers_form(self):
        refusal_schema = {"type": "object", "properties": {
            "choice": {"type": "string", "oneOf": [
                {"const": "retry_fallback", "title": "Retry with claude-opus-5"},
                {"const": "cancelled", "title": "Keep the refusal"},
            ]},
        }}
        sid = "cli-refusal-enum-match"
        self._create_cli_session(sid, [(1, 14, 3, _make_user_step(text="hi"))])
        t, out, s = self._ask_schema(sid, refusal_schema, "Retry with claude-opus-5?")
        code, _, body = self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "Retry with claude-opus-5"})
        self.assertEqual(code, 202)
        self.assertIsNone(json.loads(body)["item"])
        t.join(2)
        self.assertEqual(out["r"], {"action": "accept", "content": {"choice": "retry_fallback"}})
        self.assertFalse(any(m == "session/prompt" for m, _ in self.acp_calls))

    def test_typed_message_answers_ask_user_question_custom_field(self):
        # Claude Code's AskUserQuestion exposes `question_0` + `question_0_custom`: free text still answers it.
        ask_user_schema = {"type": "object", "properties": {
            "question_0": {"type": "string", "title": "Color", "description": "Pick a color",
                           "oneOf": [{"const": "red", "title": "Red"}, {"const": "blue", "title": "Blue"}]},
            "question_0_custom": {"type": "string", "title": "Other"},
        }}
        sid = "cli-claude-ask-custom"
        self._create_cli_session(sid, [(1, 14, 3, _make_user_step(text="hi"))])
        t, out, s = self._ask_schema(sid, ask_user_schema, "Pick a color")
        code, _, body = self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "green please"})
        self.assertEqual(code, 202)
        self.assertIsNone(json.loads(body)["item"])
        t.join(2)
        self.assertEqual(out["r"], {"action": "accept", "content": {"question_0_custom": "green please"}})
        self.assertFalse(any(m == "session/prompt" for m, _ in self.acp_calls))

    def test_set_model_declines_refusal_fallback_and_next_send_uses_new_model(self):
        # app-bugs#64: when the user switches model in the selector while a refusal-fallback prompt
        # is open, set_model declines the stale prompt so the refused turn ends immediately and the
        # following message runs on the newly selected model.
        refusal_schema = {"type": "object", "properties": {
            "choice": {"type": "string", "oneOf": [
                {"const": "retry_fallback", "title": "Retry with claude-opus-5"},
                {"const": "cancelled", "title": "Keep the refusal"},
            ]},
        }}
        sid = "claude-refusal-switch"
        s = runner.ClaudeSession(sid, self.tmp.name, account="claude-code", model="sonnet@medium")
        s.loaded = True
        runner.STORE.sessions[sid] = s
        runner.STORE.claude[sid] = {"cwd": self.tmp.name, "created": runner.now(), "model": "sonnet@medium"}

        elicit_out = {}
        turn1_done = threading.Event()
        active_model = ["sonnet"]
        prompt_runs = []

        class _FakeClaudeAcp:
            def __init__(self):
                self.ready = threading.Event()
                self.ready.set()
                self.stopped = False
                self.calls = []
                self.notifies = []

            def call(self, method, params, timeout=600, ready=True):
                self.calls.append((method, params))
                if method == "session/set_config_option" and params.get("configId") == "model":
                    active_model[0] = params.get("value")
                    return {}
                if method == "session/prompt":
                    if not prompt_runs:
                        prompt_runs.append((active_model[0], params["prompt"]))
                        elicit_out["r"] = runner.STORE.on_request("elicitation/create", {
                            "sessionId": sid, "mode": "form",
                            "message": "claude-sonnet-5-5 declined this request (frontier_llm). Retry with claude-opus-5?",
                            "requestedSchema": refusal_schema,
                        })
                        turn1_done.set()
                        return {"stopReason": "refusal"}
                    prompt_runs.append((active_model[0], params["prompt"]))
                    return {"stopReason": "end_turn"}
                return {}

            def notify(self, method, params):
                self.notifies.append((method, params))

        fake_claude = _FakeClaudeAcp()

        with mock.patch.object(runner.CLAUDE, "get", return_value=fake_claude), \
             mock.patch.object(runner.CLAUDE, "ready_for", return_value=True):
            # Turn 1 on sonnet triggers refusal-fallback prompt.
            code, _, _ = self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "first"})
            self.assertEqual(code, 202)
            for _ in range(200):
                if s.question:
                    break
                time.sleep(0.01)
            self.assertIsNotNone(s.question)

            # User switches model to claude-opus-5 -> old refusal prompt is declined right away.
            code, _, _ = self.request("POST", f"/v1/sessions/{sid}/model", body={"model": "claude-opus-5"})
            self.assertEqual(code, 200)
            self.assertTrue(turn1_done.wait(2))
            self.assertEqual(elicit_out.get("r"), {"action": "decline"})
            self.assertIsNone(s.question)
            self.assertEqual(s.model, "claude-opus-5")
            for _ in range(200):
                if not s.turn:
                    break
                time.sleep(0.01)
            self.assertFalse(s.turn)

            # Next user message runs on claude-opus-5 (not swallowed by the old refusal prompt).
            code, _, body = self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "继续"})
            self.assertEqual(code, 202)
            self.assertEqual(json.loads(body)["item"]["text"], "继续")
            for _ in range(200):
                if len(prompt_runs) >= 2:
                    break
                time.sleep(0.01)
            self.assertEqual(len(prompt_runs), 2)
            self.assertEqual(prompt_runs[1][0], "claude-opus-5")
            self.assertIn("继续", prompt_runs[1][1][0]["text"])

    def test_set_model_keeps_non_refusal_question_open(self):
        sid = "cli-ask-set-model"
        self._create_cli_session(sid, [(1, 14, 3, _make_user_step(text="hi"))])
        s = runner.STORE.sessions[sid]
        s.loaded = True
        t, out, s = self._ask(sid)
        code, _, _ = self.request("POST", f"/v1/sessions/{sid}/model", body={"model": "gemini-4-neon-low"})
        self.assertEqual(code, 200)
        self.assertIsNotNone(s.question)
        self.assertTrue(t.is_alive())
        # Clean up the pending question thread.
        runner.STORE.drop_question(s)
        t.join(2)


class BackendStabilityAndPerfTest(_SwarmdHTTPTestBase):
    def test_get_session_does_not_load_the_conversation(self):
        import time

        sid = "cli-warm-check"
        self._create_cli_session(sid, [(0, 14, 3, _make_user_step(text="hello"))])

        code, _, _ = self.request("GET", f"/v1/sessions/{sid}")
        self.assertEqual(code, 200)
        time.sleep(0.05)
        self.assertEqual([m for m, _ in self.acp_calls], [])

    def test_sse_event_keep_state_models_slim_items_and_live_throttle(self):
        import time

        self.assertEqual(runner.EVENT_KEEP, 4000)

        sid = "cli-sse-perf"
        long_thought = ("First line\n" + ("deep thought " * 60)).strip()
        s = self._create_cli_session(sid, [
            (0, 14, 3, _make_user_step(text="start")),
        ])
        runner.STORE.models = [{"id": "m1", "name": "Model One"}, {"id": "m2", "name": "Model Two"}]
        s.read_db()
        s.flush(quiet=True)

        # 1) State change without model list change -> v2 omits static models
        seq0 = runner.EVENTS.seq
        s.model = "m1"
        s.flush(quiet=False)
        evs_v2 = runner.EVENTS.since(seq0, 0.05)
        state_evs = [e for e in evs_v2 if e["type"] == "state"]
        self.assertEqual(len(state_evs), 1)
        self.assertNotIn("models", state_evs[0]["state"])
        self.assertEqual(state_evs[0]["state"]["model"], "m1")

        # 2) When models list actually changes -> v2 state DOES include updated models
        seq1 = runner.EVENTS.seq
        s.models = [{"id": "m1", "name": "Model One"}, {"id": "m3", "name": "Model Three"}]
        s.flush(quiet=False)
        evs_v2 = runner.EVENTS.since(seq1, 0.05)
        state_evs = [e for e in evs_v2 if e["type"] == "state"]
        self.assertEqual(len(state_evs), 1)
        self.assertEqual([m["id"] for m in state_evs[0]["state"]["models"]], ["m1", "m3"])

        # 3) GET /v1/sessions/<id> still returns full models for client compatibility
        code, _, raw = self.request("GET", f"/v1/sessions/{sid}")
        self.assertEqual(code, 200)
        self.assertEqual([m["id"] for m in json.loads(raw)["session"]["models"]], ["m1", "m3"])

        # 4) items SSE applies slim_item()
        _write_db(s.db_path, [
            (0, 14, 3, _make_user_step(text="start")),
            (1, 15, 3, _make_planner_step(thought=long_thought, answer="ok")),
            (2, 132, 3, _make_tool_step(name="run_command", command="echo hi", output="BIG_OUTPUT" * 40, summary="run")),
        ])
        s.db_stamp = None
        seq2 = runner.EVENTS.seq
        s.read_db()
        s.flush(quiet=False)
        v2_items = [e for e in runner.EVENTS.since(seq2, 0.05) if e["type"] == "items"]
        self.assertEqual(len(v2_items), 1)
        v2_by_id = {it["id"]: it for it in v2_items[0]["upsert"]}
        self.assertNotIn("output", v2_by_id["s2"]["tool"])
        self.assertNotIn("command", v2_by_id["s2"]["tool"])
        self.assertTrue(v2_by_id["s1t"]["text"].startswith("First line\n") and len(v2_by_id["s1t"]["text"]) <= runner.SLIM_THOUGHT_MAX + 1)

        # 5) Live streaming chunks: first chunk flushes immediately, rapid chunks within 200ms throttle,
        #    then flush after interval or when turn ends
        s.turn = True
        seq3 = runner.EVENTS.seq
        s.chunk("agent", "Hello")
        s.flush(quiet=False)
        first_evs = [e for e in runner.EVENTS.since(seq3, 0.05) if e["type"] == "items"]
        self.assertEqual(len(first_evs), 1)
        self.assertEqual(first_evs[0]["upsert"][0]["text"], "Hello")

        seq4 = runner.EVENTS.seq
        s.chunk("agent", " world")
        s.flush(quiet=False)
        self.assertEqual([e for e in runner.EVENTS.since(seq4, 0.01) if e["type"] == "items"], [])
        self.assertTrue(s.dirty)

        # Once LIVE_FLUSH_INTERVAL has passed, flush emits accumulated text
        s.last_live_flush -= runner.LIVE_FLUSH_INTERVAL + 0.05
        s.flush(quiet=False)
        next_evs = [e for e in runner.EVENTS.since(seq4, 0.05) if e["type"] == "items"]
        self.assertEqual(len(next_evs), 1)
        self.assertEqual(next_evs[0]["upsert"][0]["text"], "Hello world")
        self.assertFalse(s.dirty)

        # When turn finishes, final chunk flushes immediately without waiting for throttle window
        seq5 = runner.EVENTS.seq
        s.chunk("agent", "!")
        s.turn = False
        s.flush(quiet=False)
        end_evs = [e for e in runner.EVENTS.since(seq5, 0.05) if e["type"] == "items"]
        self.assertEqual(len(end_evs), 1)
        self.assertEqual(end_evs[0]["upsert"][0]["text"], "Hello world!")

    def test_acp_send_errors_and_prompt_deadlock_recovery(self):
        import time

        # 1) ACP._send converts OSError/AttributeError/None proc to AcpError and call() cleans pending
        acp = runner.Acp(lambda m, p: None, lambda m, p: {})
        acp.ready.set()
        with self.assertRaises(runner.AcpError):
            acp.call("session/prompt", {"sessionId": "s1"})
        self.assertEqual(acp.pending, {})

        class BrokenSocket:
            def sendall(self, data):
                raise BrokenPipeError("broken pipe")

        acp.sock = BrokenSocket()
        with self.assertRaises(runner.AcpError):
            acp.call("session/prompt", {"sessionId": "s1"})
        self.assertEqual(acp.pending, {})

        # notify() checks ready.wait return value
        acp_not_ready = runner.Acp(lambda m, p: None, lambda m, p: {})
        orig_wait = acp_not_ready.ready.wait
        acp_not_ready.ready.wait = lambda timeout=None: False
        try:
            with self.assertRaises(runner.AcpError):
                acp_not_ready.notify("session/cancel", {"sessionId": "s1"})
        finally:
            acp_not_ready.ready.wait = orig_wait

        # 2) Store._prompt recovers from unexpected exception without deadlocking inflight/turn/queue
        sid = "cli-deadlock-1"
        s = self._create_cli_session(sid, [])
        s.loaded = True

        first_started = threading.Event()
        release_first = threading.Event()
        calls = []

        def flaky_call(method, params, timeout=600, ready=True, account=None):
            calls.append((method, params))
            if len(calls) == 1:
                first_started.set()
                release_first.wait(timeout=3)
                raise BrokenPipeError("agy crashed mid-prompt")
            return {"stopReason": "end_turn"}

        runner.ACP.call = flaky_call
        c1, _, _ = self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "msg1"})
        self.assertEqual(c1, 202)
        self.assertTrue(first_started.wait(timeout=2))

        c2, _, r2 = self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "msg2", "invert": True})
        self.assertEqual(c2, 202)
        self.assertTrue(json.loads(r2)["item"].get("queued"))

        release_first.set()
        for _ in range(80):
            if not s.turn and s.inflight == 0 and len(calls) >= 2:
                break
            time.sleep(0.02)
        self.assertEqual(s.inflight, 0)
        self.assertFalse(s.turn)
        self.assertEqual(s.queue, [])
        self.assertEqual(len(calls), 2)
        # Once the queued follow-up msg2 ran and succeeded, msg1's transient crash error must not linger below it.
        self.assertFalse(any(p.get("kind") == "error" for p in s.pending))

        # A standalone unexpected crash (no follow-up turn) still surfaces its error item in s.pending.
        runner.ACP.call = lambda m, p, timeout=600, ready=True, account=None: (_ for _ in ()).throw(BrokenPipeError("agy crashed mid-prompt"))
        c3, _, _ = self.request("POST", f"/v1/sessions/{sid}/messages", body={"text": "msg3"})
        self.assertEqual(c3, 202)
        for _ in range(80):
            if any(p.get("kind") == "error" for p in s.pending) and not s.turn and s.inflight == 0:
                break
            time.sleep(0.02)
        self.assertTrue(any(p.get("kind") == "error" and "crashed" in p.get("text", "").lower() for p in s.pending))

        # 3) on_acp_exit wakes stuck requests and clears question; cancel clears s.sent
        slot = {"event": threading.Event(), "answer": "keep", "session": sid}
        runner.STORE.requests["req-1"] = slot
        s.question = {"id": "req-1", "title": "Q", "options": []}
        runner.STORE.on_acp_exit(runner.Acp(None, None, cwd=runner.STORE.acp_folder(sid)))
        self.assertTrue(slot["event"].is_set())
        self.assertIsNone(slot["answer"])
        self.assertIsNone(s.question)
        self.assertEqual(runner.STORE.requests, {})

    def test_with_db_busy_no_immutable_fallback_and_no_step_rollback(self):
        sid = "cli-db-lock"
        s = self._create_cli_session(sid, [
            (0, 14, 3, _make_user_step(text="msg 0")),
            (1, 15, 3, _make_planner_step(answer="ans 1")),
        ])
        self.assertTrue(s.read_db())
        self.assertEqual(sorted(s.steps.keys()), [0, 1])

        # 1) Busy/locked error must NOT fall back to immutable=1
        uris_seen = []

        def locked_connect(database, *args, **kwargs):
            uris_seen.append((database, kwargs.get("timeout")))
            raise sqlite3.OperationalError("database is locked")

        orig_connect = sqlite3.connect
        try:
            sqlite3.connect = locked_connect
            with self.assertRaises(sqlite3.OperationalError):
                runner.with_db(s.db_path, lambda con: None)
        finally:
            sqlite3.connect = orig_connect

        self.assertEqual(len(uris_seen), 1)
        self.assertNotIn("immutable=1", uris_seen[0][0])
        self.assertEqual(uris_seen[0][1], runner.DB_BUSY_TIMEOUT)

        # 2) read_db() preserves existing steps & db_stamp when locked
        _write_db(s.db_path, [
            (0, 14, 3, _make_user_step(text="msg 0")),
            (1, 15, 3, _make_planner_step(answer="ans 1")),
            (2, 14, 3, _make_user_step(text="msg 2")),
        ])
        st = os.stat(s.db_path)
        os.utime(s.db_path, (st.st_atime, st.st_mtime + 5))
        saved_stamp = s.db_stamp
        try:
            sqlite3.connect = locked_connect
            self.assertFalse(s.read_db())
        finally:
            sqlite3.connect = orig_connect
        self.assertEqual(sorted(s.steps.keys()), [0, 1])
        self.assertEqual(s.db_stamp, saved_stamp)

        # Next pass when lock clears reads step 2 cleanly
        self.assertTrue(s.read_db())
        self.assertEqual(sorted(s.steps.keys()), [0, 1, 2])

        # 3) Even if immutable=1 returns fewer steps (stale main file skipping -wal), read_db refuses rollback
        orig_with_db = runner._with_db
        s.db_stamp = None
        try:
            runner._with_db = lambda path, fn: (([(0, 14, 3, 10)], {}), True)
            self.assertFalse(s.read_db())
        finally:
            runner._with_db = orig_with_db
        self.assertEqual(sorted(s.steps.keys()), [0, 1, 2])

    def test_swarm_board_and_include_swarm_default_limit(self):
        coord = "coord-page-1"
        wid = "worker-page-1"
        self._create_cli_session(coord, [(0, 14, 3, _make_user_step(text="Start"))])
        self._create_cli_session(wid, [(0, 14, 3, _make_user_step(text="Work"))])

        runner.STORE.show_group({
            "session": coord, "title": "Big Board",
            "members": [{"name": "worker-a", "session": wid}],
            "posts": [{"seq": seq, "agent": "worker-a" if seq == 5 else "coordinator", "text": f"post #{seq}"} for seq in range(1, 66)],
        })

        # 1) Legacy GET /v1/swarms/<coord> (no params) returns full 65 posts
        code, _, raw = self.request("GET", f"/v1/swarms/{coord}")
        self.assertEqual(code, 200)
        doc = json.loads(raw)
        self.assertFalse(doc["board_has_older"])
        self.assertEqual(len(doc["swarm"]["board"]), 65)
        self.assertEqual(doc["swarm"]["board"][0]["seq"], 1)
        self.assertEqual(doc["swarm"]["board"][-1]["seq"], 65)

        # 4) include_swarm=1 defaults to at most 40 latest board posts with board_has_older=True
        code, _, raw_inc = self.request("GET", f"/v1/sessions/{wid}?slim=1&limit=10&include_swarm=1")
        self.assertEqual(code, 200)
        sw = json.loads(raw_inc)["session"]["swarm_detail"]
        self.assertEqual(len(sw["board"]), 40)
        self.assertEqual(sw["board"][0]["seq"], 26)
        self.assertEqual(sw["board"][-1]["seq"], 65)
        self.assertTrue(sw["board_has_older"])

    def test_caching_disk_hygiene_telemetry_and_body_timeout(self):
        import socket
        import time

        # 1) Session.summary() uses swarm_counts() and does NOT call swarm_detail()
        coord = "coord-cache-1"
        wid = "worker-cache-1"
        s_coord = self._create_cli_session(coord, [(0, 14, 3, _make_user_step(text="coord"))])
        s_worker = self._create_cli_session(wid, [(0, 14, 3, _make_user_step(text="work"))])
        s_worker.turn = True
        runner.STORE.show_group({
            "session": coord, "title": "Cache",
            "members": [{"name": "w1", "session": wid}],
            "posts": [{"seq": 1, "agent": "w1", "text": "hi"}],
        })

        detail_calls = []
        orig_detail = runner.STORE.swarm_detail

        def spy_detail(*args, **kwargs):
            detail_calls.append(args)
            return orig_detail(*args, **kwargs)

        runner.STORE.swarm_detail = spy_detail
        try:
            summ = s_coord.summary()
        finally:
            runner.STORE.swarm_detail = orig_detail
        self.assertEqual(detail_calls, [])
        self.assertEqual((summ["members"], summ["busy"]), (1, 1))

        # 2) board_snaps cached across emit_swarms calls when mt_board unchanged
        with runner.STORE.lock:
            snaps_before = runner.STORE.swarms[coord]["board_snaps"]
            runner.STORE.emit_swarms(quiet=True)
            self.assertIs(runner.STORE.swarms[coord]["board_snaps"], snaps_before)

        # 3) catalog() caches annotations by mtime/size
        ann_dir = os.path.join(self.cli_dir, "annotations")
        os.makedirs(ann_dir, exist_ok=True)
        ann_path = os.path.join(ann_dir, coord + ".pbtxt")
        with open(ann_path, "w") as f:
            f.write('title: "Cached Title"\n')
        ann_reads = []
        orig_read_ann = runner.read_annotation

        def spy_ann(p):
            ann_reads.append(p)
            return orig_read_ann(p)

        runner.read_annotation = spy_ann
        try:
            runner.STORE.catalog()
            runner.STORE.catalog()
            self.assertEqual(len(ann_reads), 1)
            self.assertEqual(s_coord.meta["title"], "Cached Title")
            with open(ann_path, "w") as f:
                f.write('title: "Updated Title"\n')
            st = os.stat(ann_path)
            os.utime(ann_path, (st.st_atime, st.st_mtime + 5))
            runner.STORE.catalog()
            self.assertEqual(len(ann_reads), 2)
            self.assertEqual(s_coord.meta["title"], "Updated Title")
        finally:
            runner.read_annotation = orig_read_ann

        # 4) Telemetry auto_vacuum=INCREMENTAL, buffered batch flush, and transaction rollback recovery
        t = runner.Telemetry(os.path.join(self.state_dir, "perf_telemetry.db"))
        t.record("ev1", ms=10)
        self.assertEqual(len(t.buffer), 1)
        rows = t.query({"kind": ["ev1"]})
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(t.buffer), 0)
        av = t._open().execute("pragma auto_vacuum").fetchone()[0]
        self.assertEqual(av, 2)  # INCREMENTAL
        # Simulate error inside transaction -> must rollback so next write works
        db = t._open()
        db.execute("begin")
        self.assertTrue(db.in_transaction)
        t.add([(runner.now(), "runner", "ev2", None, 20.0, {})], flush=True)
        self.assertFalse(db.in_transaction)
        t.flush()
        self.assertEqual(len(t.query({"kind": ["ev2"]})), 1)

        # 5) cleanup_uploads removes >7d files and empty dirs while preserving fresh files
        old_dir = os.path.join(self.uploads_dir, "old-sess")
        new_dir = os.path.join(self.uploads_dir, "new-sess")
        os.makedirs(old_dir, exist_ok=True)
        os.makedirs(new_dir, exist_ok=True)
        old_file = os.path.join(old_dir, "old.png")
        new_file = os.path.join(new_dir, "new.png")
        with open(old_file, "wb") as f:
            f.write(b"old")
        with open(new_file, "wb") as f:
            f.write(b"new")
        eight_days_ago = time.time() - 8 * 86400
        os.utime(old_file, (eight_days_ago, eight_days_ago))
        removed = runner.cleanup_uploads()
        self.assertEqual(removed, 1)
        self.assertFalse(os.path.exists(old_file))
        self.assertFalse(os.path.exists(old_dir))
        self.assertTrue(os.path.exists(new_file))

        # 6) Atomic write for models.json & settings.json leaves no temp files
        runner.STORE._models(s_coord, {"models": {"availableModels": [{"modelId": "m1", "name": "M1"}], "currentModelId": "m1"}})
        self.assertTrue(os.path.isfile(runner.MODELS_CACHE))
        runner.write_settings({"defaultModel": "m1", "useG1Credits": True})
        with open(runner.SETTINGS_FILE) as f:
            self.assertTrue(json.load(f)["useG1Credits"])
        self.assertFalse(any(n.endswith(".tmp") for n in os.listdir(self.state_dir)))

        # 7) AgyLog skips Stream goroutine exited & .worktrees/ noise
        follower = runner.AgyLog()
        follower._line("I1121 13:47:22.1 1 stream.go:10] Stream goroutine exited normally")
        follower._line("W1121 13:47:22.2 1 repo.go:426] failed to scan /Users/x/work/.worktrees/wt1")
        follower._line("E1121 13:47:22.3 1 real.go:99] real failure")
        logged = runner.TELEMETRY.query({"kind": ["agy_log"]})
        self.assertEqual(len(logged), 1)
        self.assertIn("real failure", logged[0]["msg"])

        # 8) Handler._body() times out with HTTP 408 on stalled client
        orig_timeout = runner.BODY_READ_TIMEOUT
        runner.BODY_READ_TIMEOUT = 0.15
        try:
            sock = socket.create_connection(("127.0.0.1", self.port), timeout=2)
            try:
                sock.sendall(
                    f"POST /v1/sessions/{coord}/messages HTTP/1.0\r\n"
                    f"Content-Length: 100\r\n"
                    f"Content-Type: application/json\r\n\r\n"
                    f"{{\"text\": \"incomplete".encode()
                )
                resp_bytes = b""
                while True:
                    chunk = sock.recv(4096)
                    if not chunk:
                        break
                    resp_bytes += chunk
                self.assertIn(b"408", resp_bytes.splitlines()[0])
            finally:
                sock.close()
        finally:
            runner.BODY_READ_TIMEOUT = orig_timeout

    def test_worker_model_and_cwd_fallbacks_across_states_and_updates(self):
        coord = "coord-wm-1"
        w_run = "worker-wm-run"
        w_wait = "worker-wm-wait"
        w_stop = "worker-wm-stop"
        w_own = "worker-wm-own"

        s_coord = self._create_cli_session(coord, [(0, 14, 3, _make_user_step(text="Start"))])
        s_coord.cwd = "/Users/alice/Projects/infra"
        self._create_cli_session(w_run, [(0, 14, 3, _make_user_step(text="Run"))])
        self._create_cli_session(w_wait, [(0, 14, 3, _make_user_step(text="Wait"))])
        self._create_cli_session(w_stop, [(0, 14, 3, _make_user_step(text="Stop"))])
        s_own = self._create_cli_session(w_own, [(0, 14, 3, _make_user_step(text="Own"))])
        s_own.cwd = "/tmp/wt-isolated-share"

        runner.STORE.models = [
            {"id": "gemini-4-neon-high", "name": "Gemini 4 Neon (High)"},
            {"id": "gemini-3.8-flash-low", "name": "Gemini 3.8 Flash (Low)"},
        ]

        runner.STORE.show_group({
            "session": coord, "title": "Model Fallback Swarm", "model": "gemini-4-neon-high",
            "members": [
                {"name": "monitor", "session": w_wait, "model": "gemini-4-neon-high"},
                {"name": "runner", "session": w_run, "model": "Gemini 4 Neon (High)"},
                {"name": "stopped-w", "session": w_stop, "model": "gemini-3.8-flash-low", "archived": True},
                {"name": "own-ws", "session": w_own, "model": "gemini-4-neon-high"},
            ],
        })

        # 1) Unloaded workers (waiting / working / stopped) and coordinator all return canonical model IDs
        code, _, raw = self.request("GET", f"/v1/sessions/{w_wait}?slim=1&limit=80&include_swarm=0")
        self.assertEqual(code, 200)
        sess_wait = json.loads(raw)["session"]
        self.assertEqual(sess_wait["model"], "gemini-4-neon-high")
        self.assertEqual(sess_wait["cwd"], "/Users/alice/Projects/infra")

        code, _, raw = self.request("GET", f"/v1/sessions/{w_run}?slim=1&limit=80&include_swarm=0")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw)["session"]["model"], "gemini-4-neon-high")

        code, _, raw = self.request("GET", f"/v1/sessions/{w_stop}?slim=1&limit=80&include_swarm=0")
        self.assertEqual(code, 200)
        sess_stop = json.loads(raw)["session"]
        self.assertEqual(sess_stop["model"], "gemini-3.8-flash-low")
        self.assertEqual(sess_stop["cwd"], "/Users/alice/Projects/infra")

        # Worker with its own workspace keeps its own cwd
        code, _, raw = self.request("GET", f"/v1/sessions/{w_own}?slim=1&limit=80&include_swarm=0")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw)["session"]["cwd"], "/tmp/wt-isolated-share")

        # Coordinator also gets its model from members.json when unloaded
        code, _, raw = self.request("GET", f"/v1/sessions/{coord}?slim=1&limit=80&include_swarm=0")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw)["session"]["model"], "gemini-4-neon-high")

        # 2) Info endpoint also returns effective model & cwd
        code, _, raw = self.request("GET", f"/v1/sessions/{w_wait}/info")
        self.assertEqual(code, 200)
        info_doc = json.loads(raw)
        self.assertEqual(info_doc["model"], "gemini-4-neon-high")
        self.assertEqual(info_doc["cwd"], "/Users/alice/Projects/infra")

        # 3) Switching worker model via POST /v1/sessions/<id>/model updates both session and swarm_detail
        code, _, _ = self.request("POST", f"/v1/sessions/{w_wait}/model", body={"model": "gemini-3.8-flash-low"})
        self.assertEqual(code, 200)
        code, _, raw = self.request("GET", f"/v1/sessions/{w_wait}?slim=1&limit=80&include_swarm=1")
        self.assertEqual(code, 200)
        doc = json.loads(raw)["session"]
        self.assertEqual(doc["model"], "gemini-3.8-flash-low")
        monitor_m = next(m for m in doc["swarm_detail"]["members"] if m["conversation"] == w_wait)
        self.assertEqual(monitor_m["model"], "gemini-3.8-flash-low")

        # 4) Coordinator switching a worker's model in show_group updates loaded session too
        s_run = runner.STORE.get(w_run)
        s_run.model = "gemini-4-neon-high"
        runner.STORE.show_group({
            "session": coord, "title": "Model Fallback Swarm", "model": "gemini-4-neon-high",
            "members": [{"name": "runner", "session": w_run, "model": "gemini-3.8-flash-low"}],
        })
        self.assertEqual(s_run.effective_model, "gemini-3.8-flash-low")

    def test_model_survives_restart_and_falls_back_to_default(self):
        s = self._create_cli_session("m-keep", [(0, 14, 3, _make_user_step(text="hi"))])
        other = self._create_cli_session("m-new", [(0, 14, 3, _make_user_step(text="hi"))])
        runner.STORE.default_model = "gemini-4-neon-high"
        # Never loaded: the runner's default stands in until the engine reports one.
        self.assertEqual(other.summary()["model"], "gemini-4-neon-high")
        s.model = "gemini-3.8-flash-low"
        # A restart forgets what the engine said; organize.json still has it.
        with open(runner.ORGANIZE) as f:
            runner.STORE.org = json.load(f)
        fresh = runner.Session("m-keep", "cli")
        self.assertIsNone(fresh.model)
        self.assertEqual(fresh.summary()["model"], "gemini-3.8-flash-low")


def _make_board_wakeup_step(text="[swarm] new board message #5", ts=1795220141):
    meta = _pb_bytes(1, _pb_varint(1, ts))
    note = _pb_bytes(2, _pb_bytes(1, "System Message") + _pb_bytes(10, _pb_bytes(1, text)))
    return _pb_varint(1, 101) + _pb_varint(4, 3) + _pb_bytes(5, meta) + _pb_bytes(114, note)


def _make_error_step(message="API request failed: 500", ts=1795220145):
    meta = _pb_bytes(1, _pb_varint(1, ts))
    err = _pb_bytes(3, _pb_bytes(2, message))
    return _pb_varint(1, 17) + _pb_varint(4, 3) + _pb_bytes(5, meta) + _pb_bytes(24, err)


class _RecordingApns:
    def __init__(self):
        self.alerts = []
        self.clears = []

    def dispatch(self, jobs):
        for job in jobs or []:
            kind = job.get("kind")
            if kind == "alert":
                self.alerts.append({k: v for k, v in job.items() if k != "kind"})
            elif kind == "clear":
                self.clears.append({k: v for k, v in job.items() if k != "kind"})


class NotificationAndSortStateMachineTest(_SwarmdHTTPTestBase):
    def setUp(self):
        super().setUp()
        self.rec_apns = _RecordingApns()
        runner.STORE._dispatch_apns = self.rec_apns.dispatch
        self.clock = [1795600000.0]
        runner.now = lambda: self.clock[0]

    def _register_devices(self):
        pass

    def _rewrite_steps(self, sid, steps, mtime=None):
        db_path = os.path.join(self.cli_dir, "conversations", sid + ".db")
        _write_db(db_path, steps)
        t = mtime if mtime is not None else self.clock[0]
        os.utime(db_path, (t, t))
        s = runner.STORE.get(sid, "cli")
        s.db_stamp = None
        s.read_db()
        return s

    def test_markdown_cleaning_and_english_copy_rules(self):
        raw = (
            "## Summary\n\n"
            "Check **bold_name** and _italic_ and `snake_case_var` in [PR #42](https://example.com).\n"
            "![diagram](https://example.com/a.png)\n\n"
            "| Col A | Col B |\n"
            "| --- | --- |\n"
            "| foo | bar |\n\n"
            "```python\nprint('secret')\n```\n"
            "<agent-embed type='chart'>{\"x\":1}</agent-embed>\n"
            "Part 1 · Part 2 ｜ Part 3"
        )
        cleaned = runner.clean_notification_text(raw)
        self.assertNotIn("##", cleaned)
        self.assertNotIn("**", cleaned)
        self.assertNotIn("`", cleaned)
        self.assertNotIn("https://example.com", cleaned)
        self.assertNotIn("\u00b7", cleaned)
        self.assertNotIn("|", cleaned)
        self.assertNotIn("\uff5c", cleaned)
        self.assertIn("bold_name", cleaned)
        self.assertIn("snake_case_var", cleaned)
        self.assertIn("PR #42", cleaned)
        self.assertIn("[Code]", cleaned)
        self.assertIn("[Chart]", cleaned)

        # Truncation stays <= 240 chars
        long_text = "word " * 100
        trunc = runner.clean_notification_text(long_text)
        self.assertLessEqual(len(trunc), 240)
        self.assertTrue(trunc.endswith("…"))

    def test_three_swarm_wait_trajectories_and_debounce_and_cancellation(self):
        self._register_devices()
        t0 = int(self.clock[0])

        # Boot with one session already having an initial exchange
        sid = "coord-traj-1"
        s = self._create_cli_session(
            sid,
            [
                (0, 14, 3, _make_user_step("start", ts=t0 - 100)),
                (1, 15, 3, _make_planner_step(answer="Initial reply", ts=t0 - 95)),
            ],
        )
        s.cwd = "/Users/alice/Projects/infra"
        s.meta = {"title": "Deploy Pipeline"}
        s.read_db()
        dispatches, _ = runner.STORE.process_notifications(boot=True, now_mono=100.0)
        self.assertEqual(dispatches, [])
        self.assertEqual(self.rec_apns.alerts, [])

        # Trajectory 3: pure internal coordination + swarm_wait (thought only, no agent text)
        self.clock[0] += 10
        t1 = int(self.clock[0])
        sort_before = s.summary()["sort_at"]
        self._rewrite_steps(
            sid,
            [
                (2, 101, 3, _make_board_wakeup_step(ts=t1)),
                (3, 132, 3, _make_tool_step(name="read_board", ts=t1)),
                (4, 15, 3, _make_planner_step(thought="Workers still running", answer="", ts=t1)),
                (5, 132, 3, _make_tool_step(name="post_message", ts=t1)),
                (6, 132, 2, _make_tool_step(name="swarm_wait", ts=t1)),
            ],
        )
        self.assertFalse(s.working)
        dispatches, _ = runner.STORE.process_notifications(boot=False, now_mono=110.0)
        self.assertEqual(dispatches, [])
        dispatches, _ = runner.STORE.process_notifications(boot=False, now_mono=115.0)
        self.assertEqual(dispatches, [])
        self.assertEqual(s.summary()["sort_at"], sort_before)
        self.assertLessEqual(s.summary()["unread_at"], s.summary()["read_at"])

        # Trajectory 2: agent reply followed by post_message + swarm_wait -> 0.5s fast debounce
        self.clock[0] += 10
        t2 = int(self.clock[0])
        self._rewrite_steps(
            sid,
            [
                (7, 15, 3, _make_planner_step(thought="Ready", answer="First milestone shipped.", ts=t2)),
                (8, 132, 3, _make_tool_step(name="post_message", ts=t2)),
                (9, 132, 2, _make_tool_step(name="swarm_wait", ts=t2)),
            ],
        )
        self.assertFalse(s.working)
        # First tick schedules 0.5s debounce
        dispatches, _ = runner.STORE.process_notifications(boot=False, now_mono=120.0)
        self.assertEqual(dispatches, [])
        # At +0.3s still waiting
        dispatches, _ = runner.STORE.process_notifications(boot=False, now_mono=120.3)
        self.assertEqual(dispatches, [])
        # At +0.55s fires!
        dispatches, _ = runner.STORE.process_notifications(boot=False, now_mono=120.55)
        self.assertEqual(len(dispatches), 1)
        runner.STORE._dispatch_apns(dispatches)
        self.assertEqual(len(self.rec_apns.alerts), 1)
        a = self.rec_apns.alerts[0]
        self.assertEqual(a["title"], "Deploy Pipeline")
        self.assertEqual(a["subtitle"], "infra")
        self.assertEqual(a["body"], "First milestone shipped.")
        self.assertEqual(a["category"], "SWARM_REPLY")
        self.assertEqual(a["interruption_level"], "active")
        self.assertEqual(a["collapse_id"], f"turn-{sid}")
        self.assertEqual(a["thread_id"], sid)
        self.assertEqual(a["badge"], 1)
        self.assertEqual(a["user_info"], {"kind": "turn", "session_id": sid, "step_id": "s7a",
                                          "sender": {"id": sid, "name": "Deploy Pipeline", "key": sid, "member": False}})
        self.assertGreater(s.summary()["sort_at"], sort_before)
        self.assertGreater(s.summary()["unread_at"], s.summary()["read_at"])

        # Trajectory 1 + 2.0s debounce + cancellation mid-debounce -> only last reply fires
        self.clock[0] += 10
        t3 = int(self.clock[0])
        self._rewrite_steps(
            sid,
            [(10, 15, 3, _make_planner_step(answer="Intermediate draft", ts=t3))],
        )
        dispatches, _ = runner.STORE.process_notifications(boot=False, now_mono=130.0)
        self.assertEqual(dispatches, [])
        # At +1.0s (under 2.0s slow debounce), still not fired
        dispatches, _ = runner.STORE.process_notifications(boot=False, now_mono=131.0)
        self.assertEqual(dispatches, [])
        # Working resumes before 2.0s -> cancels pending notification!
        self._rewrite_steps(
            sid,
            [(11, 132, 2, _make_tool_step(name="run_command", ts=t3 + 1))],
        )
        self.assertTrue(s.working)
        dispatches, _ = runner.STORE.process_notifications(boot=False, now_mono=131.5)
        self.assertEqual(dispatches, [])
        self.assertNotIn(sid, runner.STORE._pending_notify)

        # Tool finishes and final reply lands; s.turn drops -> 0.5s fast debounce
        s.turn = True
        runner.STORE.process_notifications(boot=False, now_mono=132.0)
        s.turn = False
        self.clock[0] += 2
        t4 = int(self.clock[0])
        self._rewrite_steps(
            sid,
            [
                (11, 132, 3, _make_tool_step(name="run_command", ts=t4 - 1)),
                (12, 15, 3, _make_planner_step(answer="Final verified answer.", ts=t4)),
            ],
        )
        self.assertFalse(s.working)
        dispatches, _ = runner.STORE.process_notifications(boot=False, now_mono=133.0)
        self.assertEqual(dispatches, [])
        dispatches, _ = runner.STORE.process_notifications(boot=False, now_mono=133.6)
        self.assertEqual(len(dispatches), 1)
        self.assertEqual(dispatches[0]["body"], "Final verified answer.")
        self.assertEqual(dispatches[0]["user_info"]["step_id"], "s12a")

    def test_boot_watermark_and_stale_max_notify_age_guard(self):
        self._register_devices()
        t_now = int(self.clock[0])

        # Unknown session with old user/agent steps + recent tool call:
        # boot must backfill sort_at from agent step (not tool), set read_at = sort_at, and not notify
        sid1 = "boot-sess-1"
        s1 = self._create_cli_session(
            sid1,
            [
                (0, 14, 3, _make_user_step("hello", ts=t_now - 1000)),
                (1, 15, 3, _make_planner_step(answer="Done earlier", ts=t_now - 900)),
                (2, 132, 3, _make_tool_step(name="read_file", ts=t_now - 10)),
            ],
        )
        s1.read_db()
        dispatches, _ = runner.STORE.process_notifications(boot=True, now_mono=10.0)
        self.assertEqual(dispatches, [])
        st1 = runner.STORE.notify_state["sessions"][sid1]
        self.assertEqual(st1["notified_step"], 1)
        self.assertEqual(st1["sort_at"], float(t_now - 900))
        self.assertEqual(st1["read_at"], float(t_now - 900))
        self.assertEqual(st1["unread_at"], 0.0)

        # Persisted session where a turn finished 600s ago (> MAX_NOTIFY_AGE=300s) while the runner was down
        sid2 = "stale-sess-2"
        s2 = self._create_cli_session(
            sid2,
            [
                (0, 14, 3, _make_user_step("hi", ts=t_now - 800)),
                (1, 15, 3, _make_planner_step(answer="Old reply during outage", ts=t_now - 600)),
            ],
        )
        s2.read_db()
        runner.STORE.notify_state["sessions"][sid2] = {
            "notified_step": 0,
            "sort_at": float(t_now - 800),
            "unread_at": 0.0,
            "read_at": float(t_now - 800),
        }
        dispatches, _ = runner.STORE.process_notifications(boot=False, now_mono=20.0)
        self.assertEqual(dispatches, [])
        dispatches, _ = runner.STORE.process_notifications(boot=False, now_mono=25.0)
        self.assertEqual(dispatches, [])
        st2 = runner.STORE.notify_state["sessions"][sid2]
        self.assertEqual(st2["notified_step"], 1)
        self.assertEqual(st2["sort_at"], float(t_now - 600))
        self.assertEqual(self.rec_apns.alerts, [])

    def test_ask_question_top_level_and_worker_and_answer_clears(self):
        self._register_devices()
        t0 = int(self.clock[0])

        coord = "coord-ask-1"
        wid = "worker-ask-1"
        s_coord = self._create_cli_session(coord, [(0, 14, 3, _make_user_step("start", ts=t0 - 50))])
        s_coord.meta = {"title": "Refactor Auth"}
        s_worker = self._create_cli_session(wid, [(0, 14, 3, _make_user_step("work", ts=t0 - 40))])
        s_coord.read_db()
        s_worker.read_db()

        runner.STORE.show_group({"session": coord, "title": "Refactor Auth", "members": [{"name": "db-migrator", "session": wid}]})
        runner.STORE.process_notifications(boot=True, now_mono=10.0)
        coord_sort_before = s_coord.summary()["sort_at"]

        # 1) Worker asks a question -> attributes to parent coordinator
        self.clock[0] += 20
        ans_box = []
        t_worker = threading.Thread(
            target=lambda: ans_box.append(
                runner.STORE.ask(
                    wid,
                    {
                        "title": "Drop legacy table?",
                        "options": [],
                        "questions": [{"key": "q1", "title": "Drop **legacy_users**?", "multi": False, "options": []}],
                    },
                )
            ),
            daemon=True,
        )
        t_worker.start()
        deadline = time.monotonic() + 2.0
        while (not s_worker.question or len(self.rec_apns.alerts) < 1) and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertIsNotNone(s_worker.question)
        rid_w = s_worker.question["id"]

        self.assertEqual(len(self.rec_apns.alerts), 1)
        alert_w = self.rec_apns.alerts[0]
        self.assertEqual(alert_w["title"], "Refactor Auth")
        self.assertEqual(alert_w["subtitle"], "db-migrator needs your answer")
        self.assertEqual(alert_w["body"], "Drop legacy_users?")
        self.assertEqual(alert_w["category"], "SWARM_QUESTION")
        self.assertEqual(alert_w["interruption_level"], "time-sensitive")
        self.assertEqual(alert_w["collapse_id"], f"q-{coord}")
        self.assertEqual(alert_w["thread_id"], coord)
        sender_w = alert_w["user_info"].pop("sender")
        self.assertEqual(
            alert_w["user_info"],
            {"kind": "question", "session_id": coord, "request_id": rid_w, "worker_id": wid},
        )
        # The worker itself is the sender, keyed by its member name like the app's swarm marks.
        self.assertEqual({k: sender_w[k] for k in ("id", "name", "key", "member")},
                         {"id": wid, "name": "db-migrator", "key": "db-migrator", "member": True})
        # Parent coordinator summary reflects waiting_on_you, sort_at, and unread
        summ = s_coord.summary()
        self.assertTrue(summ["waiting_on_you"])
        self.assertGreater(summ["sort_at"], coord_sort_before)
        self.assertGreater(summ["unread_at"], summ["read_at"])

        # Answering via HTTP clears unread & sends swarm_clear
        code, _, _ = self.request("POST", f"/v1/requests/{rid_w}", body={"answers": {"q1": "yes"}, "device_id": "iphone-1"})
        self.assertEqual(code, 200)
        t_worker.join(timeout=2.0)
        self.assertEqual(ans_box[0], {"answers": {"q1": "yes"}, "device_id": "iphone-1"})
        self.assertGreaterEqual(s_coord.summary()["read_at"], s_coord.summary()["unread_at"])
        self.assertEqual(len(self.rec_apns.clears), 1)
        self.assertEqual(self.rec_apns.clears[0]["session_id"], coord)

        # 2) Top-level session asks a question -> deduped by rid
        self.clock[0] += 10
        t_top = threading.Thread(
            target=lambda: runner.STORE.ask(coord, {"title": "Proceed to prod?", "options": []}),
            daemon=True,
        )
        t_top.start()
        deadline = time.monotonic() + 2.0
        while (not s_coord.question or len(self.rec_apns.alerts) < 2) and time.monotonic() < deadline:
            time.sleep(0.01)
        rid_top = s_coord.question["id"]
        self.assertEqual(len(self.rec_apns.alerts), 2)
        alert_top = self.rec_apns.alerts[1]
        self.assertEqual(alert_top["subtitle"], "Needs your answer")
        self.assertEqual(alert_top["body"], "Proceed to prod?")
        self.assertEqual(alert_top["user_info"], {"kind": "question", "session_id": coord, "request_id": rid_top,
                                                  "sender": {"id": coord, "name": "Refactor Auth", "key": coord, "member": False}})
        self.assertNotIn("worker_id", alert_top["user_info"])

        # Calling _prepare_question_notify_locked again with same rid is deduped
        with runner.STORE.lock:
            self.assertIsNone(runner.STORE._prepare_question_notify_locked(s_coord, s_coord.question, rid_top))

        runner.STORE.drop_question(s_coord)
        t_top.join(timeout=2.0)

    def test_kind_17_fatal_error_vs_retried_error(self):
        self._register_devices()
        t0 = int(self.clock[0])
        sid = "err-sess-1"
        s = self._create_cli_session(sid, [(0, 14, 3, _make_user_step("run", ts=t0 - 10))])
        s.meta = {"title": "Build Job"}
        s.read_db()
        runner.STORE.process_notifications(boot=True, now_mono=10.0)

        # Retried error followed by empty-answer thought -> NO notification
        self.clock[0] += 5
        t1 = int(self.clock[0])
        self._rewrite_steps(
            sid,
            [
                (1, 17, 3, _make_error_step("API error (attempt 1): EOF", ts=t1)),
                (2, 15, 3, _make_planner_step(thought="Retrying...", answer="", ts=t1)),
            ],
        )
        dispatches, _ = runner.STORE.process_notifications(boot=False, now_mono=20.0)
        self.assertEqual(dispatches, [])
        dispatches, _ = runner.STORE.process_notifications(boot=False, now_mono=25.0)
        self.assertEqual(dispatches, [])

        # Unretried fatal error -> notifies with English "Run failed"
        self.clock[0] += 5
        t2 = int(self.clock[0])
        self._rewrite_steps(sid, [(3, 17, 3, _make_error_step("Quota exceeded on model", ts=t2))])
        runner.STORE.process_notifications(boot=False, now_mono=30.0)
        dispatches, _ = runner.STORE.process_notifications(boot=False, now_mono=32.5)
        self.assertEqual(len(dispatches), 1)
        self.assertEqual(dispatches[0]["subtitle"], "Run failed")
        self.assertEqual(dispatches[0]["body"], "Quota exceeded on model")
        self.assertEqual(dispatches[0]["user_info"], {"kind": "error", "session_id": sid, "step_id": "s3",
                                                      "sender": {"id": sid, "name": "Build Job", "key": sid, "member": False}})

    def test_a_silent_turn_after_two_failed_attempts_sends_no_run_failed(self):
        # app-bugs#178: attempt 1 and attempt 2 failed, attempt 3 ended the turn with NO_REPLY.
        self._register_devices()
        t0 = int(self.clock[0])
        sid = "err-sess-2"
        s = self._create_cli_session(sid, [(0, 14, 3, _make_user_step("run", ts=t0 - 10))])
        s.meta = {"title": "Patrol"}
        s.read_db()
        runner.STORE.process_notifications(boot=True, now_mono=10.0)
        self.clock[0] += 5
        t1 = int(self.clock[0])
        self._rewrite_steps(sid, [
            (1, 17, 3, _make_error_step("API error (attempt 1): EOF", ts=t1)),
            (2, 17, 3, _make_error_step("API error (attempt 2): EOF", ts=t1)),
            (3, 15, 3, _make_planner_step(answer="NO_REPLY", ts=t1)),
        ])
        for mono in (20.0, 25.0, 40.0):
            dispatches, _ = runner.STORE.process_notifications(boot=False, now_mono=mono)
            self.assertEqual(dispatches, [])
        with runner.STORE.lock:
            self.assertIsNone(runner.STORE._latest_notifiable_step(s))
            self.assertIsNone(runner.STORE._latest_worker_output_step(s))
            self.assertEqual(runner.STORE._backfill_sort_at(s), t0 - 10)

    def test_concurrent_tools_and_workers_never_reorder_sidebar_sort_at(self):
        t0 = int(self.clock[0])
        s_old = self._create_cli_session("sess-old", [(0, 14, 3, _make_user_step("old", ts=t0 - 200))])
        s_new = self._create_cli_session("sess-new", [(0, 14, 3, _make_user_step("new", ts=t0 - 50))])
        s_worker = self._create_cli_session("sess-w", [(0, 14, 3, _make_user_step("w", ts=t0 - 40))])
        for sid, ts in (("sess-old", t0 - 200), ("sess-new", t0 - 50), ("sess-w", t0 - 40)):
            # On the test clock, not the wall clock (the files would otherwise be newer than t1).
            os.utime(os.path.join(self.cli_dir, "conversations", sid + ".db"), (ts, ts))
        s_old.read_db()
        s_new.read_db()
        s_worker.read_db()

        runner.STORE.show_group({"session": "sess-old", "title": "Old Swarm", "members": [{"name": "w1", "session": "sess-w"}]})
        runner.STORE.process_notifications(boot=True, now_mono=10.0)

        self.assertEqual([x["id"] for x in runner.STORE.list()], ["sess-new", "sess-old"])
        old_sort_at = s_old.summary()["sort_at"]

        # Tool calls, thought, board wakeup on sess-old and replies on worker update db mtime,
        # but must NEVER change sess-old's sort_at or sidebar position!
        self.clock[0] += 100
        t1 = int(self.clock[0])
        self._rewrite_steps(
            "sess-old",
            [
                (1, 101, 3, _make_board_wakeup_step(ts=t1)),
                (2, 132, 3, _make_tool_step(name="run_command", ts=t1)),
                (3, 15, 3, _make_planner_step(thought="Thinking hard", answer="", ts=t1)),
            ],
            mtime=float(t1),
        )
        self._rewrite_steps(
            "sess-w",
            [(1, 15, 3, _make_planner_step(answer="Worker finished sub-task", ts=t1))],
            mtime=float(t1),
        )
        # Organize (rename/avatar) must also NOT change sort_at
        code, _, _ = self.request("POST", "/v1/sessions/sess-old/organize", body={"title": "Renamed", "shape": "nuage"})
        self.assertEqual(code, 200)

        runner.STORE.process_notifications(boot=False, now_mono=20.0)
        runner.STORE.process_notifications(boot=False, now_mono=25.0)
        self.assertEqual(s_old.summary()["sort_at"], old_sort_at)
        self.assertGreater(s_old.summary()["updated"], s_new.summary()["updated"])
        # Order stays stable: sess-new still first!
        self.assertEqual([x["id"] for x in runner.STORE.list()], ["sess-new", "sess-old"])

        # User sending a message to sess-old bumps sort_at WITHOUT unread blue dot or alert push
        self.clock[0] += 10
        code, _, _ = self.request("POST", "/v1/sessions/sess-old/messages", body={"text": "ping"})
        self.assertEqual(code, 202)
        self.assertEqual([x["id"] for x in runner.STORE.list()], ["sess-old", "sess-new"])
        self.assertLessEqual(s_old.summary()["unread_at"], s_old.summary()["read_at"])
        self.assertEqual(self.rec_apns.alerts, [])

    def test_presence_suppression_read_endpoint_and_device_registration(self):
        self._register_devices()
        t0 = int(self.clock[0])
        sid1 = "pres-sess-1"
        sid2 = "pres-sess-2"
        s1 = self._create_cli_session(sid1, [(0, 14, 3, _make_user_step("hi", ts=t0 - 20))])
        s2 = self._create_cli_session(sid2, [(0, 14, 3, _make_user_step("hi2", ts=t0 - 10))])
        s1.read_db()
        s2.read_db()
        runner.STORE.process_notifications(boot=True, now_mono=10.0)

        # Device mac-1 is actively viewing sid1 -> turn completion suppressed & auto-read
        code, _, raw = self.request(
            "POST",
            "/v1/presence",
            body={"device_id": "mac-1", "active_session": sid1, "active": True},
        )
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw)["ttl"], 60.0)

        self.clock[0] += 5
        self._rewrite_steps(sid1, [(1, 15, 3, _make_planner_step(answer="Seen live", ts=int(self.clock[0])))])
        runner.STORE.process_notifications(boot=False, now_mono=20.0)
        dispatches, _ = runner.STORE.process_notifications(boot=False, now_mono=22.5)
        self.assertEqual(dispatches, [])
        self.assertEqual(self.rec_apns.alerts, [])
        self.assertLessEqual(s1.summary()["unread_at"], s1.summary()["read_at"])

        # Presence lease expires after 60s -> next turn DOES notify
        self.clock[0] += 65
        self._rewrite_steps(sid1, [(2, 15, 3, _make_planner_step(answer="After idle", ts=int(self.clock[0])))])
        self._rewrite_steps(sid2, [(1, 15, 3, _make_planner_step(answer="Second unread", ts=int(self.clock[0])))])
        runner.STORE.process_notifications(boot=False, now_mono=30.0)
        dispatches, _ = runner.STORE.process_notifications(boot=False, now_mono=32.5)
        self.assertEqual(len(dispatches), 2)
        runner.STORE._dispatch_apns(dispatches)
        # Both sessions unread -> badge is 2
        self.assertEqual(self.rec_apns.alerts[-1]["badge"], 2)

        # POST /v1/sessions/<sid1>/read from mac-1 -> clears blue dot, emits SSE, sends swarm_clear to iphone-1 only with badge=1
        runner.STORE._emit_list_locked(quiet=True)  # what the pump's first round does
        seq_before = runner.EVENTS.seq
        code, _, raw = self.request("POST", f"/v1/sessions/{sid1}/read", body={"device_id": "mac-1"})
        self.assertEqual(code, 200)
        res = json.loads(raw)
        self.assertTrue(res["ok"])
        self.assertEqual(res["unread_count"], 1)
        self.assertGreaterEqual(s1.summary()["read_at"], s1.summary()["unread_at"])

        evs = runner.EVENTS.since(seq_before, 0.05)
        ev_types = [e["type"] for e in evs]
        self.assertIn("state", ev_types)
        # The row's read time travels in its `state`; `list` is for rows that come or go.
        self.assertNotIn("list", ev_types)

        self.assertEqual(len(self.rec_apns.clears), 1)
        clr = self.rec_apns.clears[0]
        self.assertEqual(clr["session_id"], sid1)
        self.assertEqual(clr["badge"], 1)

        # Verify notify_state.json persisted cleanly on disk
        with open(runner.notify_state_path(), encoding="utf-8") as f:
            persisted = json.load(f)
        self.assertIn(sid1, persisted["sessions"])

    def test_dismiss_preserves_unread_dedupes_silent_clears_and_reconciles_state(self):
        self._register_devices()

        t0 = int(self.clock[0])
        coord = "sync-coord-1"
        worker = "sync-worker-1"
        other = "sync-other-2"
        s_coord = self._create_cli_session(coord, [(0, 14, 3, _make_user_step("start", ts=t0 - 30))])
        s_worker = self._create_cli_session(worker, [(0, 14, 3, _make_user_step("subtask", ts=t0 - 25))])
        s_other = self._create_cli_session(other, [(0, 14, 3, _make_user_step("hello", ts=t0 - 20))])
        s_coord.read_db()
        s_worker.read_db()
        s_other.read_db()

        runner.STORE.show_group({"session": coord, "title": "ReqChain", "members": [{"name": "worker-1", "session": worker}]})
        runner.STORE.process_notifications(boot=True, now_mono=10.0)

        # 1) Turn finishes on coord -> alert sent, alert_at set -> appears in GET /v1/notifications/state active_alerts
        self.clock[0] += 10
        self._rewrite_steps(coord, [(1, 15, 3, _make_planner_step(answer="Milestone done", ts=int(self.clock[0])))])
        runner.STORE.process_notifications(boot=False, now_mono=20.0)
        dispatches, _ = runner.STORE.process_notifications(boot=False, now_mono=22.5)
        self.assertEqual(len(dispatches), 1)
        runner.STORE._dispatch_apns(dispatches)
        self.assertEqual(len(self.rec_apns.alerts), 1)

        code, _, raw = self.request("GET", "/v1/notifications/state")
        self.assertEqual(code, 200)
        sync_st = json.loads(raw)
        self.assertIn(coord, sync_st["active_alerts"])
        self.assertNotIn(coord, sync_st["cleared"])
        self.assertEqual(sync_st["unread_count"], 1)

        # 2) Dismiss on Mac via worker ID -> resolves to parent coord, preserves unread & badge=1,
        #    broadcasts silent clear to iphone-1 & ipad-1 (excluding mac-1), includes worker in extra_session_ids
        self.clock[0] += 3
        code, _, raw = self.request(
            "POST",
            f"/v1/sessions/{worker}/notifications/dismiss",
            body={"device_id": "mac-1"},
        )
        self.assertEqual(code, 200)
        res = json.loads(raw)
        self.assertTrue(res["ok"])
        self.assertEqual(res["session_id"], coord)
        self.assertTrue(res["cleared"])
        self.assertEqual(res["unread_count"], 1)
        # Unread state preserved!
        self.assertGreater(s_coord.summary()["unread_at"], s_coord.summary()["read_at"])
        self.assertEqual(len(self.rec_apns.clears), 1)
        clr = self.rec_apns.clears[0]
        self.assertEqual(clr["session_id"], coord)
        self.assertEqual(clr["badge"], 1)
        self.assertIn(worker, clr.get("extra_session_ids") or [])

        # Foreground reconciliation state now marks coord (and its worker) as cleared, NOT active!
        code, _, raw = self.request("GET", "/v1/notifications/state")
        self.assertEqual(code, 200)
        sync_st = json.loads(raw)
        self.assertNotIn(coord, sync_st["active_alerts"])
        self.assertIn(coord, sync_st["cleared"])
        self.assertIn(worker, sync_st["cleared"])
        self.assertEqual(sync_st["unread_count"], 1)

        # 3) Repeat dismiss sends ZERO redundant silent pushes
        self.clock[0] += 2
        code, _, raw = self.request(
            "POST",
            f"/v1/sessions/{coord}/notifications/dismiss",
            body={"device_id": "mac-1"},
        )
        self.assertEqual(code, 200)
        self.assertFalse(json.loads(raw)["cleared"])
        self.assertEqual(len(self.rec_apns.clears), 1)

        # 4) Marking coord read after dismiss transitions unread -> read (badge 1 -> 0) and sends 1 badge/clear sync;
        #    subsequent redundant /read calls (e.g. from sending messages) send ZERO silent pushes!
        self.clock[0] += 5
        code, _, raw = self.request("POST", f"/v1/sessions/{coord}/read", body={"device_id": "mac-1"})
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(raw)["cleared"])
        self.assertEqual(json.loads(raw)["unread_count"], 0)
        self.assertEqual(len(self.rec_apns.clears), 2)
        self.assertEqual(self.rec_apns.clears[1]["badge"], 0)

        for _ in range(3):
            self.clock[0] += 5
            code, _, raw = self.request("POST", f"/v1/sessions/{coord}/read", body={"device_id": "mac-1"})
            self.assertEqual(code, 200)
            self.assertFalse(json.loads(raw)["cleared"])
        self.assertEqual(len(self.rec_apns.clears), 2)

        # 5) Quick-reply path: alert on `other`, then POST /messages (marks user activity/read) BEFORE POST /read ->
        #    POST /read MUST STILL send 1 silent clear because alert_at > cleared_at, and piggyback recently cleared `coord`!
        self.clock[0] += 10
        self._rewrite_steps(other, [(1, 15, 3, _make_planner_step(answer="Ready for review", ts=int(self.clock[0])))])
        runner.STORE.process_notifications(boot=False, now_mono=40.0)
        dispatches, _ = runner.STORE.process_notifications(boot=False, now_mono=42.5)
        self.assertEqual(len(dispatches), 1)
        runner.STORE._dispatch_apns(dispatches)

        self.clock[0] += 4
        code, _, _ = self.request("POST", f"/v1/sessions/{other}/messages", body={"text": "Looks good"})
        self.assertEqual(code, 202)
        code, _, raw = self.request("POST", f"/v1/sessions/{other}/read", body={"device_id": "mac-1"})
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(raw)["cleared"])
        self.assertEqual(len(self.rec_apns.clears), 3)
        last_clr = self.rec_apns.clears[2]
        self.assertEqual(last_clr["session_id"], other)
        self.assertIn(coord, last_clr.get("extra_session_ids") or [])

        # Follow-up redundant /read on `other` sends 0 silent pushes
        code, _, raw = self.request("POST", f"/v1/sessions/{other}/read", body={"device_id": "mac-1"})
        self.assertEqual(code, 200)
        self.assertFalse(json.loads(raw)["cleared"])
        self.assertEqual(len(self.rec_apns.clears), 3)

    def test_badge_and_unread_count_only_count_visible_top_level_sessions(self):
        self._register_devices()
        t0 = int(self.clock[0])
        coord = "badge-coord-1"
        worker = "badge-worker-1"
        deleted = "badge-deleted-1"
        archived = "badge-archived-1"
        orphan_worker = "badge-orphan-worker-1"

        s_coord = self._create_cli_session(coord, [(0, 14, 3, _make_user_step("coord", ts=t0 - 40))])
        s_worker = self._create_cli_session(worker, [(0, 14, 3, _make_user_step("worker", ts=t0 - 35))])
        s_deleted = self._create_cli_session(deleted, [(0, 14, 3, _make_user_step("temp", ts=t0 - 30))])
        s_archived = self._create_cli_session(archived, [(0, 14, 3, _make_user_step("old", ts=t0 - 25))])
        s_orphan = self._create_cli_session(orphan_worker, [(0, 14, 3, _make_user_step("orphan", ts=t0 - 20))])
        s_orphan.meta["parent"] = "nonexistent-coord"
        for sess in (s_coord, s_worker, s_deleted, s_archived, s_orphan):
            sess.read_db()

        runner.STORE.show_group({"session": "nonexistent-coord", "title": "Ghost Swarm", "members": [{"name": "orphan-1", "session": orphan_worker}]})
        runner.STORE.show_group({"session": coord, "title": "Badge Swarm", "members": [{"name": "worker-1", "session": worker}]})
        runner.STORE.process_notifications(boot=True, now_mono=10.0)

        # Inject stale unread/alert records in notify_state for:
        # 1) worker child session, 2) completely missing/deleted session ID
        self.clock[0] += 5
        t_stale = float(self.clock[0])
        with runner.STORE.lock:
            runner.STORE.notify_state["sessions"][worker] = {
                "notified_step": 1,
                "sort_at": t_stale,
                "unread_at": t_stale,
                "read_at": t_stale - 10.0,
                "alert_at": t_stale,
                "dismissed_at": 0.0,
                "cleared_at": 0.0,
            }
            runner.STORE.notify_state["sessions"]["ghost-deleted-sid"] = {
                "notified_step": 5,
                "sort_at": t_stale,
                "unread_at": t_stale,
                "read_at": t_stale - 10.0,
                "alert_at": t_stale,
                "dismissed_at": 0.0,
                "cleared_at": 0.0,
            }
            # Orphan worker asking a question must never increment unread or send an alert
            q_dispatch = runner.STORE._prepare_question_notify_locked(
                s_orphan,
                {"title": "Orphan?", "options": [], "questions": [{"key": "q", "title": "Orphan?"}]},
                "rid-orphan-1",
            )
            self.assertIsNone(q_dispatch)

        # No visible top-level session is unread -> unread_count == 0 and stale worker/ghost are cleared (never active)
        code, _, raw = self.request("GET", "/v1/notifications/state")
        self.assertEqual(code, 200)
        st = json.loads(raw)
        self.assertEqual(st["unread_count"], 0)
        self.assertEqual(st["active_alerts"], [])
        self.assertIn(worker, st["cleared"])
        self.assertIn("ghost-deleted-sid", st["cleared"])

        # Mark read via worker cleans up stale worker notify_state and keeps unread_count == 0. Its leftover
        # alert (a worker pushes while pinned) gets its own clear.
        code, _, raw = self.request("POST", f"/v1/sessions/{worker}/read", body={"device_id": "mac-1"})
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw)["unread_count"], 0)
        self.assertEqual([c["session_id"] for c in self.rec_apns.clears], [worker])
        self.rec_apns.clears.clear()
        w_meta = runner.STORE.notify_state["sessions"][worker]
        self.assertGreaterEqual(w_meta["read_at"], w_meta["unread_at"])

        # Make `deleted` and `archived` both genuinely unread (2 top-level unread sessions)
        self.clock[0] += 10
        self._rewrite_steps(deleted, [(1, 15, 3, _make_planner_step(answer="Temp done", ts=int(self.clock[0])))])
        self._rewrite_steps(archived, [(1, 15, 3, _make_planner_step(answer="Archive me", ts=int(self.clock[0])))])
        runner.STORE.process_notifications(boot=False, now_mono=20.0)
        dispatches, _ = runner.STORE.process_notifications(boot=False, now_mono=22.5)
        self.assertEqual(len(dispatches), 2)
        self.assertEqual(dispatches[-1]["badge"], 2)
        runner.STORE._dispatch_apns(dispatches)

        # Delete `deleted`'s .db file on disk and poll/catalog -> unread_count drops to 1 and `deleted` leaves active_alerts
        os.unlink(s_deleted.db_path)
        self.assertTrue(s_deleted.read_db())
        runner.STORE.catalog()
        self.assertNotIn(deleted, runner.STORE.sessions)
        code, _, raw = self.request("GET", "/v1/notifications/state")
        self.assertEqual(code, 200)
        st = json.loads(raw)
        self.assertEqual(st["unread_count"], 1)
        self.assertEqual(st["active_alerts"], [archived])
        self.assertIn(deleted, st["cleared"])

        # Archive `archived` -> clears unread & alert, sends silent clear with badge == 0, unread_count == 0
        self.clock[0] += 5
        code, _, _ = self.request("POST", f"/v1/sessions/{archived}/organize", body={"archived": True})
        self.assertEqual(code, 200)
        self.assertEqual(len(self.rec_apns.clears), 1)
        self.assertEqual(self.rec_apns.clears[0]["session_id"], archived)
        self.assertEqual(self.rec_apns.clears[0]["badge"], 0)

        code, _, raw = self.request("GET", "/v1/notifications/state")
        self.assertEqual(code, 200)
        st = json.loads(raw)
        self.assertEqual(st["unread_count"], 0)
        self.assertEqual(st["active_alerts"], [])
        self.assertIn(archived, st["cleared"])

        # Top-level list matches: 0 unread top-level sessions
        listed = runner.STORE.list()
        self.assertEqual([x["id"] for x in listed], [coord])
        self.assertLessEqual(listed[0]["unread_at"], listed[0]["read_at"])

    def test_answer_in_a_turn_agy_keeps_open_marks_unread(self):
        self._register_devices()
        t0 = int(self.clock[0])
        sid = "open-turn-1"
        s = self._create_cli_session(sid, [(0, 14, 3, _make_user_step("start", ts=t0 - 100))])
        s.read_db()
        runner.STORE.process_notifications(boot=True, now_mono=100.0)
        self.clock[0] += 5
        s = self._rewrite_steps(sid, [
            (0, 14, 3, _make_user_step("start", ts=t0 - 100)),
            (1, 15, 3, _make_planner_step(answer="Done.", ts=int(self.clock[0]))),
        ])
        s.turn = True  # agy holds the prompt open after the final answer
        self.clock[0] += runner.ANSWERED_AFTER + 1
        self.assertTrue(s.working)
        self.assertFalse(s.busy)
        for mono in (200.0, 205.0, 210.0):
            runner.STORE.process_notifications(boot=False, now_mono=mono)
        self.assertGreater(s.summary()["unread_at"], s.summary()["read_at"])


    def test_worker_dot_after_a_post_not_after_checks_and_reading_it_keeps_coordinator(self):
        self._register_devices()
        t0 = int(self.clock[0])
        coord, worker = "wdot-coord", "wdot-worker"
        s_coord = self._create_cli_session(coord, [(0, 14, 3, _make_user_step("go", ts=t0 - 50))])
        s_worker = self._create_cli_session(worker, [(0, 14, 3, _make_user_step("brief", ts=t0 - 40))])
        for sess in (s_coord, s_worker):
            sess.read_db()
        runner.STORE.show_group({"session": coord, "members": [{"name": "w", "session": worker}]})
        runner.STORE.process_notifications(boot=True, now_mono=10.0)

        def unread(sid):
            x = runner.STORE.sessions[sid].summary()
            return x["unread_at"] > x["read_at"]

        # A round of checks that ends back in a wait: nothing to read, no dot.
        self.clock[0] += 5
        ts = int(self.clock[0])
        steps = [(0, 14, 3, _make_user_step("brief", ts=t0 - 40)),
                 (1, 132, 3, _make_tool_step("run_command", ts=ts)),
                 (2, 132, 3, _make_tool_step("swarm_wait", ts=ts))]
        self._rewrite_steps(worker, steps)
        runner.STORE.process_notifications(boot=False, now_mono=20.0)
        self.assertFalse(unread(worker))

        # A board post, then back to waiting: the worker's row is unread, with no push or badge.
        self.clock[0] += 5
        ts = int(self.clock[0])
        steps += [(3, 132, 3, _make_tool_step("post_message", args={"content": "@coordinator [done] ok"}, ts=ts)),
                  (4, 132, 3, _make_tool_step("swarm_wait", ts=ts))]
        self._rewrite_steps(worker, steps)
        dispatches, _ = runner.STORE.process_notifications(boot=False, now_mono=30.0)
        self.assertEqual(dispatches, [])
        self.assertTrue(unread(worker))
        self.assertEqual(runner.STORE._unread_count_locked(), 0)
        runner.STORE.org["sessions"].setdefault(worker, {})["pinned"] = 1.0
        pins = runner.STORE.sessions[coord].summary()["pinned_workers"]
        self.assertEqual([(p["id"], p["unread_at"] > p["read_at"], p["asking"]) for p in pins], [(worker, True, False)])

        # The coordinator answers too; reading the worker leaves the coordinator's dot alone.
        self.clock[0] += 5
        self._rewrite_steps(coord, [(0, 14, 3, _make_user_step("go", ts=t0 - 50)),
                                    (1, 15, 3, _make_planner_step(answer="Done.", ts=int(self.clock[0])))])
        runner.STORE.process_notifications(boot=False, now_mono=40.0)
        runner.STORE.process_notifications(boot=False, now_mono=43.0)
        self.assertTrue(unread(coord))
        code, _, _ = self.request("POST", f"/v1/sessions/{worker}/read", body={"device_id": "mac-1"})
        self.assertEqual(code, 200)
        self.assertFalse(unread(worker))
        self.assertTrue(unread(coord))

    def test_turn_push_only_for_sidebar_conversations_pinned_workers_follow_live_pin(self):
        """the user 2026-12-05: a finished turn pushes for every conversation the sidebar shows (top-level
        chats, pinned or not, and the workers pinned under them); an unpinned worker stays silent."""
        self._register_devices()
        t0 = int(self.clock[0])
        chat, pinned_chat, coord, worker, remote = ("pn-chat", "pn-pinned-chat", "pn-coord", "pn-worker",
                                                    "pn-remote-worker")
        sessions = {sid: self._create_cli_session(sid, [(0, 14, 3, _make_user_step("go", ts=t0 - 50))])
                    for sid in (chat, pinned_chat, coord, worker, remote)}
        for sid, sess in sessions.items():
            sess.meta = {"title": sid}
            sess.read_db()
        runner.STORE.org["sessions"].setdefault(pinned_chat, {})["pinned"] = 1.0
        runner.STORE.show_group({"session": coord, "members": [
            {"name": "w", "session": worker},
            {"name": "r", "session": remote},
        ]})
        runner.STORE.process_notifications(boot=True, now_mono=10.0)
        steps = {sid: [(0, 14, 3, _make_user_step("go", ts=t0 - 50))] for sid in sessions}
        mono = [10.0]

        def reply(*sids):
            self.clock[0] += 5
            for sid in sids:
                steps[sid].append((len(steps[sid]), 15, 3, _make_planner_step(answer="done %s" % sid, ts=int(self.clock[0]))))
                self._rewrite_steps(sid, steps[sid])
            mono[0] += 10
            runner.STORE.process_notifications(boot=False, now_mono=mono[0])
            mono[0] += runner.TURN_DEBOUNCE_SLOW + 0.1
            out, _ = runner.STORE.process_notifications(boot=False, now_mono=mono[0])
            return sorted(d["session_id"] for d in out if d["kind"] == "alert")

        # Top-level (pinned or not) push; the unpinned workers only light their own dot.
        self.assertEqual(reply(chat, pinned_chat, worker, remote), sorted([chat, pinned_chat]))
        w = sessions[worker].summary()
        self.assertGreater(w["unread_at"], w["read_at"])

        # Pinned in the app (org) or by its lead on another machine (swarmd's member pin): both push now.
        code, _, _ = self.request("POST", f"/v1/sessions/{worker}/organize", body={"pinned": True})
        self.assertEqual(code, 200)
        runner.STORE.show_group({"session": coord, "members": [
            {"name": "w", "session": worker},
            {"name": "r", "session": remote, "pinned": 5.0},
        ]})
        self.assertEqual(reply(worker, remote), sorted([worker, remote]))
        sync = runner.STORE.notification_sync_state()
        self.assertIn(worker, sync["active_alerts"])
        self.assertNotIn(worker, sync["cleared"])

        # Reading the pinned worker clears its own push and leaves the coordinator alone.
        self.rec_apns.clears.clear()
        code, _, _ = self.request("POST", f"/v1/sessions/{worker}/read", body={"device_id": "mac-1"})
        self.assertEqual(code, 200)
        self.assertTrue(any(c["session_id"] == worker for c in self.rec_apns.clears))

        # Unpinned again: silent from the next reply on.
        code, _, _ = self.request("POST", f"/v1/sessions/{worker}/organize", body={"pinned": False})
        self.assertEqual(code, 200)
        self.assertEqual(reply(worker, chat), [chat])

    def test_no_reply_turn_suppresses_push_unread_and_sort_while_staying_visible(self):
        t0 = int(self.clock[0])
        coord = "eeeeeeee-1111-4000-8000-000000000001"
        worker = "eeeeeeee-1111-4000-8000-000000000002"
        self._register_devices()
        s_coord = self._create_cli_session(coord, [
            (0, 14, 3, _make_user_step("start", ts=t0 - 120)),
            (1, 15, 3, _make_planner_step(answer="Initial answer.", ts=t0 - 110)),
        ])
        s_worker = self._create_cli_session(worker, [(0, 14, 3, _make_user_step("brief", ts=t0 - 100))])
        s_coord.read_db()
        s_worker.read_db()
        runner.STORE.show_group({"session": coord, "members": [{"name": "w", "session": worker}]})
        runner.STORE.process_notifications(boot=True, now_mono=10.0)

        # Leave an unread real reply on the coordinator first so we also verify a silent wake does not wipe it.
        self.clock[0] += 5
        coord_steps = [
            (0, 14, 3, _make_user_step("start", ts=t0 - 120)),
            (1, 15, 3, _make_planner_step(answer="Initial answer.", ts=t0 - 110)),
            (2, 14, 3, _make_user_step("check?", ts=t0 - 20)),
            (3, 15, 3, _make_planner_step(answer="Real update.", ts=int(self.clock[0]))),
        ]
        self._rewrite_steps(coord, coord_steps)
        runner.STORE.process_notifications(boot=False, now_mono=20.0)
        self.clock[0] += 3
        dispatches, _ = runner.STORE.process_notifications(boot=False, now_mono=23.0)
        self.assertEqual(len(dispatches), 1)
        before = runner.STORE.sessions[coord].summary()
        self.assertTrue(before["unread_at"] > before["read_at"])
        self.assertEqual(before["preview"], "Real update.")

        # Now a board wake arrives, model writes mid-turn narration then ends with NO_REPLY.
        self.clock[0] += 30
        wake_text = "New posts for you on the board, lead.\n\n## proj#2 Interim\nFrom w to lead, 2026-12-03 08:30\n\nstill working"
        coord_steps += [
            (4, 14, 3, _make_user_step(wake_text, ts=int(self.clock[0]) - 2)),
            (5, 15, 3, _make_planner_step(answer="Let me check.", ts=int(self.clock[0]) - 1)),
            (6, 132, 3, _make_tool_step("run_command", ts=int(self.clock[0]) - 1)),
            (7, 15, 3, _make_planner_step(answer="NO_REPLY", ts=int(self.clock[0]))),
        ]
        self._rewrite_steps(coord, coord_steps)
        runner.STORE.process_notifications(boot=False, now_mono=60.0)
        dispatches, _ = runner.STORE.process_notifications(boot=False, now_mono=65.0)
        self.assertEqual(dispatches, [])
        after = runner.STORE.sessions[coord].summary()
        self.assertEqual(after["sort_at"], before["sort_at"])
        self.assertTrue(after["unread_at"] > after["read_at"])
        self.assertEqual(after["preview"], "Real update.")
        # Literal NO_REPLY stays visible in the transcript items for observation.
        self.assertTrue(any(it.get("kind") == "agent" and it.get("text") == "NO_REPLY"
                            for it in runner.STORE.sessions[coord].items()))

        # Worker waking, posting, and ending with NO_REPLY also stays read (no unread dot).
        self.clock[0] += 5
        w_steps = [
            (0, 14, 3, _make_user_step("brief", ts=t0 - 100)),
            (1, 14, 3, _make_user_step(wake_text, ts=int(self.clock[0]) - 1)),
            (2, 132, 3, _make_tool_step("post_message", args={"content": "note"}, ts=int(self.clock[0]) - 1)),
            (3, 15, 3, _make_planner_step(answer="`NO_REPLY`.", ts=int(self.clock[0]))),
        ]
        self._rewrite_steps(worker, w_steps)
        runner.STORE.process_notifications(boot=False, now_mono=70.0)
        w_sum = runner.STORE.sessions[worker].summary()
        self.assertFalse(w_sum["unread_at"] > w_sum["read_at"])

        # Looser NO_REPLY prefix: models that keep talking right after NO_REPLY are still silent.
        self.assertTrue(runner.is_no_reply("NO_REPLYContext: waiting for task-241"))
        self.assertTrue(runner.is_no_reply("  `NO_REPLY` extra words"))
        self.assertFalse(runner.is_no_reply("No, reply later"))
        self.clock[0] += 10
        w_steps += [
            (4, 14, 3, _make_user_step(wake_text, ts=int(self.clock[0]) - 1)),
            (5, 15, 3, _make_planner_step(answer="NO_REPLYContext: still waiting", ts=int(self.clock[0]))),
        ]
        self._rewrite_steps(worker, w_steps)
        runner.STORE.process_notifications(boot=False, now_mono=85.0)
        self.assertFalse(runner.STORE.sessions[worker].summary()["unread_at"] > runner.STORE.sessions[worker].summary()["read_at"])

    def test_state_exposes_next_wake_and_background_tasks_with_descriptions(self):
        t0 = int(self.clock[0])
        sid = "eeeeeeee-2222-4000-8000-000000000001"
        s = self._create_cli_session(sid, [
            (0, 14, 3, _make_user_step("run tests", ts=t0 - 30)),
            (1, 132, 1, _make_tool_step("run_command",
                                        args={"CommandLine": "pytest -v tests/", "toolSummary": "Unit test execution"},
                                        ts=t0 - 25)),
            (2, 15, 3, _make_planner_step(answer="Started tests in background.", ts=t0 - 20)),
        ])
        s.read_db()
        s.updated = t0 - 20
        runner.STORE.sessions[sid] = s
        st = s.state()
        self.assertEqual(len(st["background_tasks"]), 1)
        self.assertEqual(st["background_tasks"][0]["title"], "Unit test execution")
        self.assertEqual(st["background_tasks"][0]["step_id"], "s1")
        self.assertEqual(st["pose"], "watching")
        self.assertIsNone(st["next_wake"])

        # Board wake from swarmd names updates next_wake and sets pose to parked when idle.
        self._rewrite_steps(sid, [
            (0, 14, 3, _make_user_step("run tests", ts=t0 - 20)),
            (1, 132, 3, _make_tool_step("run_command",
                                        args={"CommandLine": "pytest -v tests/", "toolSummary": "Unit test execution"},
                                        ts=t0 - 10)),
            (2, 15, 3, _make_planner_step(answer="Done.", ts=t0 - 5)),
        ])
        runner.STORE.board_directory({"agents": {"mon": {"session": sid, "label": "Monitor", "wake": t0 + 300}}})
        st2 = runner.STORE.sessions[sid].state()
        self.assertEqual(st2["background_tasks"], [])
        self.assertEqual(st2["next_wake"], float(t0 + 300))
        self.assertEqual(st2["pose"], "parked")

        # Claude Code background Bash tracks description until terminal task-notification.
        csid = "eeeeeeee-2222-4000-8000-000000000002"
        cpath = os.path.join(self.tmp.name, csid + ".jsonl")
        lines = [
            {"type": "assistant", "timestamp": "2026-12-03T02:00:00Z", "message": {"content": [
                {"type": "tool_use", "id": "tu1", "name": "Bash",
                 "input": {"command": "npm run build && npm test", "description": "Build and run tests", "run_in_background": True}},
            ]}},
            {"type": "user", "timestamp": "2026-12-03T02:00:01Z",
             "toolUseResult": {"backgroundTaskId": "bg123"},
             "message": {"content": [
                 {"type": "tool_result", "tool_use_id": "tu1", "content": "Command running in background with ID: bg123."},
             ]}},
            {"type": "assistant", "timestamp": "2026-12-03T02:00:02Z", "message": {"content": [
                {"type": "text", "text": "Running in background."},
            ]}},
        ]
        with open(cpath, "w") as f:
            for ln in lines:
                f.write(json.dumps(ln) + "\n")
        cs = runner.ClaudeSession(csid, cwd=self.tmp.name)
        cs._path = cpath
        cs.read_db()
        # Keep task fresh relative to mocked clock and turn answered
        cs.updated = t0 - 20
        cs._bg_tasks["bg123"]["since"] = t0 - 20
        cst = cs.state()
        self.assertEqual(len(cst["background_tasks"]), 1)
        self.assertEqual(cst["background_tasks"][0]["title"], "Build and run tests")
        self.assertEqual(cst["background_tasks"][0]["step_id"], "s1")
        self.assertEqual(cst["pose"], "watching")

        with open(cpath, "a") as f:
            f.write(json.dumps({
                "type": "user", "timestamp": "2026-12-03T02:01:00Z",
                "origin": {"kind": "task-notification"},
                "message": {"content": "<task-notification>\n<task-id>bg123</task-id>\n<status>completed</status>\n</task-notification>"},
            }) + "\n")
        cs.read_db()
        self.assertEqual(cs.state()["background_tasks"], [])

    def test_message_after_claude_answered_with_background_subagent_does_not_cancel(self):
        # Claude Code keeps session/prompt open after its reply while a background subagent runs; a cancel then
        # killed the subagent (2026-12-03). The message goes in as a new prompt instead.
        t0 = int(self.clock[0])
        csid = "eeeeeeee-3333-4000-8000-0000000000bb"
        cpath = os.path.join(self.tmp.name, csid + ".jsonl")
        lines = [
            {"type": "user", "timestamp": "2026-12-03T02:00:00Z", "message": {"content": "sign me up"}},
            {"type": "assistant", "timestamp": "2026-12-03T02:00:01Z", "message": {"content": [
                {"type": "tool_use", "id": "tu1", "name": "Agent",
                 "input": {"description": "Register", "prompt": "go", "run_in_background": True}}]}},
            {"type": "user", "timestamp": "2026-12-03T02:00:02Z", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "tu1", "content": "Async agent launched successfully."}]}},
            {"type": "assistant", "timestamp": "2026-12-03T02:00:03Z", "message": {"content": [
                {"type": "text", "text": "Started, three lines at once."}]}},
        ]
        with open(cpath, "w") as f:
            for ln in lines:
                f.write(json.dumps(ln) + "\n")
        cs = runner.ClaudeSession(csid, cwd=self.tmp.name)
        cs._path = cpath
        cs.read_db()
        cs.loaded = True
        cs.turn = True  # the first prompt is still open
        runner.STORE.sessions[csid] = cs
        fake = mock.MagicMock()
        fake.ready.is_set.return_value = True
        prompted = threading.Event()
        fake.call.side_effect = lambda method, params, timeout=None, ready=True: (prompted.set(), {"stopReason": "end_turn"})[1]
        with mock.patch.object(runner.CLAUDE, "get", lambda account=None: fake), \
                mock.patch.object(runner.CLAUDE, "ready_for", lambda account=None: True):
            item = runner.STORE.send(cs, "fill in my details")
            self.assertTrue(prompted.wait(3))
        self.assertFalse(item.get("queued"))
        self.assertNotIn("session/cancel", [c.args[0] for c in fake.notify.call_args_list])
        self.assertIn("session/prompt", [c.args[0] for c in fake.call.call_args_list])

        # A reply still streaming is steered as before.
        cs.turn = True
        cs.tail_open, cs.tail = True, [{"ts": runner.now()}]
        with mock.patch.object(runner.CLAUDE, "get", lambda account=None: fake), \
                mock.patch.object(runner.CLAUDE, "ready_for", lambda account=None: True):
            runner.STORE.send(cs, "stop, different plan")
        self.assertIn("session/cancel", [c.args[0] for c in fake.notify.call_args_list])

    def test_background_tasks_ignores_foreground_output_and_clears_on_host_restart(self):
        t0 = int(self.clock[0])

        # 1. Foreground Claude Bash whose stdout contains "background" and "ID: ..." must NOT register.
        csid = "eeeeeeee-3333-4000-8000-000000000001"
        cpath = os.path.join(self.tmp.name, csid + ".jsonl")
        fg_lines = [
            {"type": "assistant", "timestamp": "2026-12-03T02:00:00Z", "message": {"content": [
                {"type": "tool_use", "id": "tu_fg", "name": "Bash",
                 "input": {"command": "cat BoardPane.swift | head -80; sed -n 1,200p Web/board.js"}},
            ]}},
            {"type": "user", "timestamp": "2026-12-03T02:00:01Z",
             "toolUseResult": {"stdout": ".background(Color.paper)\nlet sessionID: String\nid: a\n", "stderr": ""},
             "message": {"content": [
                 {"type": "tool_result", "tool_use_id": "tu_fg",
                  "content": ".background(Color.paper)\nlet sessionID: String\nid: a\n"},
             ]}},
            {"type": "assistant", "timestamp": "2026-12-03T02:00:02Z", "message": {"content": [
                {"type": "text", "text": "Read the files."},
            ]}},
        ]
        with open(cpath, "w") as f:
            for ln in fg_lines:
                f.write(json.dumps(ln) + "\n")
        cs = runner.ClaudeSession(csid, cwd=self.tmp.name)
        cs._path = cpath
        cs.read_db()
        cs.updated = t0 - 20
        self.assertEqual(cs.state()["background_tasks"], [])
        self.assertEqual(cs.state()["pose"], "idle")

        # 2. Real Claude background task clears on on_acp_exit AND is filtered when host restarted after task.since.
        with open(cpath, "a") as f:
            f.write(json.dumps({"type": "assistant", "timestamp": "2026-12-03T02:01:00Z", "message": {"content": [
                {"type": "tool_use", "id": "tu_bg", "name": "Bash",
                 "input": {"command": "pytest", "description": "Run tests", "run_in_background": True}},
            ]}}) + "\n")
            f.write(json.dumps({"type": "user", "timestamp": "2026-12-03T02:01:01Z",
                                "toolUseResult": {"backgroundTaskId": "bg999"},
                                "message": {"content": [
                                    {"type": "tool_result", "tool_use_id": "tu_bg",
                                     "content": "Command running in background with ID: bg999."},
                                ]}}) + "\n")
            f.write(json.dumps({"type": "assistant", "timestamp": "2026-12-03T02:01:02Z", "message": {"content": [
                {"type": "text", "text": "Waiting on tests."},
            ]}}) + "\n")
        cs.read_db()
        cs.updated = t0 - 20
        cs._bg_tasks["bg999"]["since"] = t0 - 30
        runner.STORE.sessions[csid] = cs
        self.assertEqual(len(cs.state()["background_tasks"]), 1)
        self.assertEqual(cs.state()["pose"], "watching")

        fake_acp = mock.MagicMock(kind="claude", account="claude-code", cwd=runner.HOME, started=float(t0 - 10))
        fake_acp.alive.return_value = True
        with mock.patch.dict(runner.CLAUDE.by_account, {"claude-code": fake_acp}):
            # Host started at t0 - 10, after bg999 started at t0 - 30 -> stale task dropped.
            self.assertEqual(cs.state()["background_tasks"], [])
            self.assertEqual(cs.state()["pose"], "idle")

        # Re-add task and verify on_acp_exit clears it immediately.
        cs._bg_tasks["bg999"] = {"id": "bg999", "kind": "task", "title": "Run tests", "since": t0 - 5, "step_id": "s4"}
        runner.STORE.on_acp_exit(fake_acp)
        self.assertEqual(cs._bg_tasks, {})
        self.assertEqual(cs.state()["background_tasks"], [])
        self.assertEqual(cs.state()["pose"], "idle")

        # 3. agy: non-backgroundable unfinished tool (read_file) never shows; unfinished run_command clears on host exit.
        asid = "eeeeeeee-3333-4000-8000-000000000002"
        s = self._create_cli_session(asid, [
            (0, 14, 3, _make_user_step("inspect", ts=t0 - 40)),
            (1, 132, 1, _make_tool_step("read_file", args={"Path": "/tmp/a.py"}, ts=t0 - 35)),
            (2, 15, 3, _make_planner_step(answer="Done.", ts=t0 - 30)),
        ])
        s.read_db()
        s.updated = t0 - 30
        runner.STORE.sessions[asid] = s
        self.assertEqual(s.state()["background_tasks"], [])
        self.assertEqual(s.state()["pose"], "idle")

        self._rewrite_steps(asid, [
            (0, 14, 3, _make_user_step("run", ts=t0 - 40)),
            (1, 132, 1, _make_tool_step("run_command", args={"CommandLine": "sleep 60", "toolSummary": "Wait job"}, ts=t0 - 25)),
            (2, 15, 3, _make_planner_step(answer="Started.", ts=t0 - 20)),
        ])
        s = runner.STORE.sessions[asid]
        s.updated = t0 - 20
        self.assertEqual(len(s.state()["background_tasks"]), 1)
        fake_agy = mock.MagicMock(kind="agy", cwd=runner.STORE.acp_folder(asid), started=float(t0 - 5))
        fake_agy.alive.return_value = True
        runner.STORE.on_acp_exit(fake_agy)
        self.assertEqual(s.state()["background_tasks"], [])
        self.assertEqual(s.state()["pose"], "idle")

    def test_background_task_command_title_fallback(self):
        # When Claude Code omits Bash.description (very common in practice), unwrap timeout/ssh/shell
        # wrappers into a short readable label instead of dumping raw shell soup.
        cases = [
            (
                "timeout 1500 ssh -o BatchMode=yes personal-mac 'zsh -lc \"iosdev ship swarm 2>&1 | tail -12\"'",
                "iosdev ship swarm on personal-mac",
            ),
            (
                "timeout 900 ssh -o BatchMode=yes personal-mac 'zsh -lc \"iosdev sim swarm --ref fix/foo --wait 8\"'",
                "iosdev sim swarm on personal-mac",
            ),
            (
                "ssh personal-mac 'export PATH=$HOME/.local/bin:$PATH; ~/.local/bin/iosdev ship swarm --ref main'",
                "iosdev ship swarm on personal-mac",
            ),
            (
                "cd /Users/alice/Projects/infra/apps/swarm/ios && timeout 1500 scripts/remote-sim.sh --device iphone --uitest-file scripts/sim/ComposerStillUITests.swift --ref fix/foo",
                "ComposerStillUITests",
            ),
            (
                "cd /tmp/netmeas && /usr/bin/python3 meter2.py 660 > /tmp/netmeas/out.log 2>&1",
                "python3 meter2.py",
            ),
            (
                "python3 -m unittest test_runner.NotificationAndSortStateMachineTest",
                "unittest test_runner",
            ),
            (
                "bash /Users/alice/Projects/infra/apps/swarm/runner/install.sh work-mac main",
                "install.sh",
            ),
            (
                'until [ "$(date +%H%M)" -ge 2250 ]; do sleep 20; done; iosdev ship swarm',
                "background command",
            ),
            (
                "ssh personal-mac 'while true; do sleep 5; done'",
                "command on personal-mac",
            ),
            (
                "node apps/swarm/ios/scripts/web-shots.js /tmp/out",
                "node web-shots.js",
            ),
        ]
        for cmd, want in cases:
            self.assertEqual(runner._command_bg_title(cmd), want, cmd)

        # Explicit description still wins in ClaudeSession._bg_result; missing description uses fallback.
        csid = "ffffffff-4444-4000-8000-000000000003"
        t0 = int(self.clock[0])
        ts_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t0 - 15))
        p = os.path.join(self.tmp.name, "claude-bg-fallback.jsonl")
        entries = [
            {"type": "assistant", "timestamp": ts_iso, "message": {"role": "assistant", "content": [
                {"type": "tool_use", "id": "tu-nodesc", "name": "Bash",
                 "input": {"command": "timeout 1500 ssh -o BatchMode=yes personal-mac 'zsh -lc \"iosdev ship swarm 2>&1 | tail -12\"'",
                           "run_in_background": True}},
            ]}},
            {"type": "user", "timestamp": ts_iso, "toolUseResult": {"backgroundTaskId": "bg-nodesc"},
             "message": {"role": "user", "content": [
                 {"type": "tool_result", "tool_use_id": "tu-nodesc",
                  "content": "Command running in background with ID: bg-nodesc."},
             ]}},
        ]
        with open(p, "w") as f:
            for e in entries:
                f.write(json.dumps(e) + "\n")
        cs = runner.ClaudeSession(csid, cwd=self.tmp.name)
        cs._path = p
        cs.read_db()
        cs.updated = t0 - 15
        tasks = cs.state()["background_tasks"]
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]["title"], "iosdev ship swarm on personal-mac")
        self.assertEqual(runner._tool_bg_title({"desc": "Ship TestFlight", "command": "ssh personal-mac iosdev ship swarm"}), "Ship TestFlight")
        self.assertEqual(runner._tool_bg_title({"command": "ssh personal-mac 'iosdev ship swarm'"}), "iosdev ship swarm on personal-mac")

    def test_strip_no_reply_lines_both_engines_and_mid_turn(self):
        # Unit checks for strip_no_reply_lines: strips stray standalone NO_REPLY lines while
        # keeping pure NO_REPLY silent markers, fenced code blocks, and inline prose intact.
        self.assertEqual(
            runner.strip_no_reply_lines("Build 395 正在上传 TestFlight，等它跑完。\n\nNO_REPLY"),
            "Build 395 正在上传 TestFlight，等它跑完。",
        )
        self.assertEqual(runner.strip_no_reply_lines("第一段\nNO_REPLY\n第二段"), "第一段\n第二段")
        self.assertEqual(runner.strip_no_reply_lines("Done.\n`NO_REPLY`."), "Done.")
        self.assertEqual(runner.strip_no_reply_lines("Done.\n**NO_REPLY**"), "Done.")
        self.assertEqual(runner.strip_no_reply_lines("Done.\nNO_REPLYContext: waiting"), "Done.")
        self.assertEqual(runner.strip_no_reply_lines("Done.\n\nNO_", live=True), "Done.")
        self.assertEqual(runner.strip_no_reply_lines("Done.\n\nNote: ok", live=True), "Done.\n\nNote: ok")
        self.assertEqual(runner.strip_no_reply_lines("NO_REPLY"), "NO_REPLY")
        fenced = "说明：\n```\nNO_REPLY\n```\n结束。"
        self.assertEqual(runner.strip_no_reply_lines(fenced), fenced)
        prose = "提示词里的 NO_REPLY 表示本轮静默。"
        self.assertEqual(runner.strip_no_reply_lines(prose), prose)

        t0 = int(self.clock[0])
        # 1. Claude Code engine (app-bugs#35 repro): trailing NO_REPLY line stripped at source,
        #    and mid-turn standalone NO_REPLY before a later visible reply dropped from items().
        csid = "ffffffff-5555-4000-8000-000000000004"
        ts_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t0 - 10))
        p = os.path.join(self.tmp.name, "claude-mid-noreply.jsonl")
        entries = [
            {"type": "user", "timestamp": ts_iso, "message": {"role": "user", "content": "OK 来吧 A"}},
            {"type": "assistant", "timestamp": ts_iso, "message": {"role": "assistant", "content": [
                {"type": "text", "text": "NO_REPLY"},
            ]}},
            {"type": "assistant", "timestamp": ts_iso, "message": {"role": "assistant", "content": [
                {"type": "text", "text": "Build 395 正在上传 TestFlight，等它跑完。\n\nNO_REPLY"},
            ]}},
        ]
        with open(p, "w") as f:
            for e in entries:
                f.write(json.dumps(e) + "\n")
        cs = runner.ClaudeSession(csid, cwd=self.tmp.name)
        cs._path = p
        cs.read_db()
        agent_texts = [it["text"] for it in cs.items() if it.get("kind") == "agent"]
        self.assertEqual(agent_texts, ["Build 395 正在上传 TestFlight，等它跑完。"])

        # 2. agy engine: mid-turn standalone NO_REPLY dropped and trailing NO_REPLY line stripped,
        #    including while streaming via self.tail.
        asid = "ffffffff-5555-4000-8000-000000000005"
        s = self._create_cli_session(asid, [
            (0, 14, 3, _make_user_step("OK 来吧 A", ts=t0 - 30)),
            (1, 15, 3, _make_planner_step(answer="NO_REPLY", ts=t0 - 25)),
            (2, 132, 3, _make_tool_step("run_command", ts=t0 - 20)),
            (3, 15, 3, _make_planner_step(answer="Build 395 正在上传 TestFlight，等它跑完。\n\nNO_REPLY", ts=t0 - 15)),
        ])
        s.read_db()
        self.assertEqual(
            [it["text"] for it in s.items() if it.get("kind") == "agent"],
            ["Build 395 正在上传 TestFlight，等它跑完。"],
        )
        s.turn = True
        s.tail = [{"id": "live1", "kind": "agent", "live": True, "text": "Streaming line.\n\nNO_", "base": 10, "ts": t0}]
        live_texts = [it["text"] for it in s.items() if it.get("live") and it.get("kind") == "agent"]
        self.assertEqual(live_texts, ["Streaming line."])

class SwarmdReplaySuppressionTest(_SwarmdHTTPTestBase):
    def test_async_session_load_history_replay_is_suppressed_and_tail_capped(self):
        sid = "replay-storm-session"
        steps = [
            (0, 14, 3, _make_user_step("Earlier question 1", ts=1795220100)),
            (1, 15, 3, _make_planner_step(thought="Thinking 1", answer="Earlier answer 1", ts=1795220105)),
            (2, 14, 3, _make_user_step("Earlier question 2", ts=1795220110)),
            (3, 15, 3, _make_planner_step(thought="Thinking 2", answer="Earlier answer 2", ts=1795220115)),
        ]
        s = self._create_cli_session(sid, steps)
        s.read_db()
        self.assertGreaterEqual(len(s.db_items), 4)

        # Simulate agy acp's async session/load: session/load returns immediately and then
        # blasts historical session/update notifications right as session/prompt starts.
        runner.STORE.ensure_loaded(s)
        self.assertTrue(s.loaded)
        self.assertGreater(s.replay_until, time.monotonic())

        runner.STORE.on_notify("session/update", {
            "sessionId": sid,
            "update": {"sessionUpdate": "available_commands_update", "availableCommands": []},
        })
        runner.STORE.on_notify("session/update", {
            "sessionId": sid,
            "update": {"sessionUpdate": "session_info_update", "title": "Historical Title"},
        })
        runner.STORE.on_notify("session/update", {
            "sessionId": sid,
            "update": {"sessionUpdate": "user_message_chunk", "content": {"type": "text", "text": "Earlier question 1"}},
        })
        for i in range(12):
            runner.STORE.on_notify("session/update", {
                "sessionId": sid,
                "update": {"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": f"Old thought {i}"}},
            })
            runner.STORE.on_notify("session/update", {
                "sessionId": sid,
                "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": f"Old answer {i}"}},
            })
            runner.STORE.on_notify("session/update", {
                "sessionId": sid,
                "update": {"sessionUpdate": "tool_call", "toolCallId": f"old-tc-{i}", "title": f"Old tool {i}", "status": "completed"},
            })

        # None of the async historical replay chunks should pollute s.tail.
        self.assertEqual(s.tail, [])

        # Once the replay window settles, genuine live turn chunks flow into s.tail normally,
        # and s.tail stays bounded (<= 4 items).
        s.replay_until = time.monotonic() - 0.1
        for i in range(6):
            runner.STORE.on_notify("session/update", {
                "sessionId": sid,
                "update": {"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": f"Live thought {i}"}},
            })
            runner.STORE.on_notify("session/update", {
                "sessionId": sid,
                "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": f"Live reply {i}"}},
            })

        self.assertGreater(len(s.tail), 0)
        self.assertLessEqual(len(s.tail), 4)
        self.assertEqual(s.tail[-1]["text"], "Live reply 5")

    def test_new_session_and_live_turn_metadata_never_suppress_or_wipe_live_tail(self):
        # Brand-new session (loaded via session/new, never session/load -> loaded_at == 0)
        sid_new = "new-session-live"
        with runner.STORE.lock:
            s_new = runner.Session(sid_new, "cli")
            s_new.loaded = True
            runner.STORE.sessions[sid_new] = s_new

        runner.STORE.on_notify("session/update", {
            "sessionId": sid_new,
            "update": {"sessionUpdate": "available_commands_update", "availableCommands": []},
        })
        runner.STORE.on_notify("session/update", {
            "sessionId": sid_new,
            "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Hello "}},
        })
        # Mid-turn auto-title session_info_update must not wipe live tail or suppress subsequent chunks
        runner.STORE.on_notify("session/update", {
            "sessionId": sid_new,
            "update": {"sessionUpdate": "session_info_update", "title": "Generated Title"},
        })
        runner.STORE.on_notify("session/update", {
            "sessionId": sid_new,
            "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "world!"}},
        })
        self.assertEqual(len(s_new.tail), 1)
        self.assertEqual(s_new.tail[0]["text"], "Hello world!")
        self.assertEqual(s_new.replay_until, 0.0)

        # Already-loaded session whose initial grace window expired: mid-turn session_info_update must not wipe live tail
        sid_loaded = "loaded-session-live"
        steps = [
            (0, 14, 3, _make_user_step("Initial Q", ts=1795220200)),
            (1, 15, 3, _make_planner_step(thought="Initial T", answer="Initial A", ts=1795220205)),
        ]
        s_loaded = self._create_cli_session(sid_loaded, steps)
        s_loaded.read_db()
        runner.STORE.ensure_loaded(s_loaded)
        # Unconfirmed initial grace window does not slide forever on chunks
        orig_until = s_loaded.replay_until
        runner.STORE.on_notify("session/update", {
            "sessionId": sid_loaded,
            "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Grace chunk"}},
        })
        self.assertEqual(s_loaded.replay_until, orig_until)

        # Once expired, live reply streams and survives mid-turn session_info_update
        s_loaded.replay_until = time.monotonic() - 0.1
        runner.STORE.on_notify("session/update", {
            "sessionId": sid_loaded,
            "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Live "}},
        })
        runner.STORE.on_notify("session/update", {
            "sessionId": sid_loaded,
            "update": {"sessionUpdate": "session_info_update", "title": "Updated Title"},
        })
        runner.STORE.on_notify("session/update", {
            "sessionId": sid_loaded,
            "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "answer"}},
        })
        self.assertEqual(len(s_loaded.tail), 1)
        self.assertEqual(s_loaded.tail[0]["text"], "Live answer")




class AskedQuestionSlimTest(unittest.TestCase):
    def test_saved_thought_keeps_one_paragraph_per_section_in_slim_items(self):
        headed = {"id": "s3t", "kind": "thought", "text": "**Reading**\n\nThe user wants a plan.**Drafting**\n\nFirst I'll list.\n\n**Checking**\n\nDone."}
        self.assertEqual(runner.slim_item(headed)["text"], "**Reading**\n\n**Drafting**\n\n**Checking**")
        plain = {"id": "s4t", "kind": "thought", "text": "Looking at the files.\nThen more.\n\nSecond idea here.\n\n" + "x" * 700}
        self.assertEqual(runner.slim_item(plain)["text"].split("\n\n")[:2], ["Looking at the files.\nThen more.", "Second idea here."])
        self.assertEqual(len(runner.slim_item(plain)["text"].split("\n\n")[2]), runner.SLIM_THOUGHT_MAX + 1)

    def test_answered_question_keeps_questions_and_answers_in_slim_items(self):
        opts = ["(Recommended) " + "务实长程训练环境" * 30, "标杆级多阶段" * 30, "分层双轨" * 30]
        args = {"questions": [{"is_multi_select": False, "options": opts, "question": "合格标准定在哪一档？"}]}
        output = "A1: " + opts[0]
        items = runner.step_items(0, 132, 3, _make_tool_step(
            name="ask_question", args=args, verb="", icon="", summary="", command=None, output=output))
        tool = runner.slim_item(items[0])["tool"]
        self.assertEqual(json.loads(tool["args"])["questions"][0]["options"], opts)
        self.assertEqual(tool["output"], output)
        other = runner.step_items(0, 132, 3, _make_tool_step(
            name="view_file", args={"Path": "/x"}, verb="", icon="", summary="", command=None, output="hi"))
        self.assertNotIn("output", runner.slim_item(other[0])["tool"])


class ChecklistTest(unittest.TestCase):
    def test_update_steps_carries_the_whole_list_into_slim_items(self):
        steps = [{"title": "Build  kit", "status": "done"}, {"title": "Smoke test", "status": "in_progress"},
                 {"title": "Launch", "status": "weird"}, {"title": "", "status": "pending"}] + \
                [{"title": "Step %d with a long enough title to blow past the args clip" % i, "status": "pending"} for i in range(10)]
        items = runner.step_items(0, 132, 3, _make_tool_step(
            name="update_steps", args={"steps": steps}, verb="", icon="", summary="", command=None, output="OK"))
        tool = runner.slim_item(items[0])["tool"]
        self.assertEqual(len(tool["steps"]), 13)
        self.assertEqual(tool["steps"][:3], [{"title": "Build kit", "status": "done"},
                                             {"title": "Smoke test", "status": "in_progress"},
                                             {"title": "Launch", "status": "pending"}])
        self.assertEqual(tool["act"], ["Update steps", "Update steps"])
        self.assertTrue(tool["detail"].startswith("1 of 14 done"))


class AgyOfflineStartTest(unittest.TestCase):
    def test_reads_the_process_log(self):
        with tempfile.TemporaryDirectory() as d:
            def write(pid, *lines):
                with open(os.path.join(d, "acp-server-20261127_150313-%d.log" % pid), "w") as f:
                    f.write("\n".join(lines) + "\n")
            write(1, 'E1127 errorreport.go:282] Failed to poll ListExperiments: error getting token source: '
                     'You are not logged into Antigravity.',
                  'I1127 http_helpers.go:787] URL: https://x.googleapis.com/v1internal:loadCodeAssist Trace: 0x1')
            write(2, 'W1127 cache.go:169] Cache(loadCodeAssistResponse): Singleflight refresh failed: '
                     'Post "https://x.googleapis.com/v1internal:loadCodeAssist": EOF')
            write(3, 'E1127 errorreport.go:282] Failed to poll ListExperiments: Post "https://x/v1internal:listExperiments": EOF')
            self.assertFalse(runner.agy_started_offline(1, d))
            self.assertTrue(runner.agy_started_offline(2, d))
            self.assertTrue(runner.agy_started_offline(3, d))
            self.assertFalse(runner.agy_started_offline(4, d))


class ComposerMenusTest(unittest.TestCase):
    def test_remember_commands_dedupes_and_keeps_order(self):
        old = runner.COMMANDS_CACHE
        with tempfile.TemporaryDirectory() as d:
            runner.COMMANDS_CACHE = os.path.join(d, "commands.json")
            try:
                out = runner.remember_commands(runner.clean_commands([
                    {"name": "goal", "description": "Run until done."},
                    {"name": "gws", "description": "first"},
                    {"name": "/gws", "description": "second"},
                    {"name": ""},
                ]))
                self.assertEqual([c["name"] for c in out], ["goal", "gws"])
                self.assertEqual(out[1]["description"], "first")
                with open(runner.COMMANDS_CACHE) as f:
                    self.assertEqual(json.load(f), out)
            finally:
                runner.COMMANDS_CACHE = old

    def test_agy_commands_prefers_the_conversations_own_list(self):
        class P:
            def __init__(self, account, cwd, commands, per):
                self.account, self.cwd = account, cwd
                self.commands, self.session_commands = commands, per

        class Pool:
            def __init__(self, procs):
                self._p = procs

            def procs(self):
                return self._p

        class Store:
            def acp_folder(self, sid, cwd=None):
                return "/w"

            def acp_key(self, sid, cwd=None):
                return runner.AcpPool.key("/w", "antigravity")

        full = [{"name": "swarm"}, {"name": "goal"}]
        narrow = [{"name": "goal"}]
        other = [{"name": "swarm"}]
        # Two accounts configured, so the keys of the same folder really differ.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = os.path.join(tmp.name, "agy-accounts.json")
        with open(cfg, "w") as f:
            json.dump([{"id": "antigravity"}, {"id": "antigravity-2", "home": "/h2"}], f)
        saved_cfg = agyaccount.ACCOUNTS_FILE
        agyaccount.ACCOUNTS_FILE = cfg
        self.addCleanup(lambda: setattr(agyaccount, "ACCOUNTS_FILE", saved_cfg))
        key = runner.AcpPool.key("/w", "antigravity")
        old = runner.ACP, runner.STORE
        runner.ACP, runner.STORE = Pool([P(key[0], key[1], full, {"coord": narrow})]), Store()
        try:
            self.assertEqual(runner.agy_commands("coord"), narrow)
            self.assertEqual(runner.agy_commands("other"), full)
            self.assertEqual(runner.agy_commands(folder="/w"), full)
            # The second account has its own process for the same folder, with its own list.
            two = runner.AcpPool.key("/w", "antigravity-2")
            runner.ACP = Pool([P(key[0], key[1], full, {}), P(two[0], two[1], other, {})])
            self.assertEqual(runner.agy_commands("coord"), full)
        finally:
            runner.ACP, runner.STORE = old


class BugReportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = (runner.TELEMETRY, runner.REPORTS)
        runner.TELEMETRY = runner.Telemetry(os.path.join(self.tmp.name, "telemetry.db"))
        runner.REPORTS = os.path.join(self.tmp.name, "reports")

    def tearDown(self):
        runner.TELEMETRY, runner.REPORTS = self.saved
        self.tmp.cleanup()

    def test_report_saves_files_and_one_timeline(self):
        t = time.time()
        runner.log("before the report")
        runner.TELEMETRY.record("acp_slow", ms=3200.0, method="session/load")
        body = {
            "t": t, "device": "iphone", "build": 350, "note": "composer jumped", "id": "r1",
            "screenshot": base64.b64encode(b"\xff\xd8jpeg").decode(),
            "context": {"chat": "abc"},
            "app": [{"t": t - 2, "kind": "keyboard", "phase": "will_show"}],
            "web": [{"name": "chat", "trace": {"events": [{"t": t - 1, "kind": "dock", "rect": [0, 700, 390, 90]}]}}],
            "hub": {"events": [{"t": t - 3, "kind": "v1", "path": "/v1/sessions"}]},
        }
        out = runner.save_report(body)
        self.assertEqual(out["id"], "r1")
        with open(os.path.join(out["path"], "screenshot.jpg"), "rb") as f:
            self.assertEqual(f.read(), b"\xff\xd8jpeg")
        with open(os.path.join(out["path"], "report.json")) as f:
            saved = json.load(f)
        self.assertNotIn("screenshot", saved)
        self.assertTrue(any(e["kind"] == "log" and "before the report" in e["text"] for e in saved["runner"]["recent"]))
        with open(os.path.join(out["path"], "timeline.txt")) as f:
            timeline = f.read()
        self.assertIn("composer jumped", timeline)
        order = [k for k in ("v1", "keyboard", "dock", "REPORT") if k]
        positions = [timeline.index(" %s " % k) for k in order]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("acp_slow", timeline)
        self.assertIn("web:chat", timeline)


class ClaudeHostAccountTest(unittest.TestCase):
    """A Claude host taken over after claude-accounts.json changed is restarted on the account it now names."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.patch = mock.patch.object(runner, "CLAUDE_ACCOUNTS_FILE", os.path.join(self.tmp, "claude-accounts.json"))
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def host(self, account_dir):
        a = runner.Acp(lambda *a: None, lambda *a: None, cwd=runner.HOME, kind="claude", account="claude-code")
        a.account_dir = account_dir
        a.ready.set()
        return a

    def test_host_on_the_default_slot_is_wrong_once_the_list_names_another(self):
        self.assertFalse(self.host("").wrong_account())
        with open(runner.CLAUDE_ACCOUNTS_FILE, "w") as f:
            json.dump([{"id": "claude-code", "name": "Claude 1", "dir": "~/.claude-one"}], f)
        self.assertTrue(self.host("").wrong_account())
        self.assertFalse(self.host(os.path.expanduser("~/.claude-one")).wrong_account())
        agy = self.host("")
        agy.kind = "agy"
        self.assertFalse(agy.wrong_account())


class ZombieWorkingAndErrorTest(_SwarmdHTTPTestBase):
    """app-bugs#80: stale self.running from before a host restart must not linger as working=True for 2 hours."""

    def test_zombie_running_cutoff_for_cli_claude_and_preserving_live_hosts(self):
        t0 = 1_800_000_000.0
        with mock.patch.object(runner, "now", lambda: t0):
            # 1) Board cli session with stale RUNNING step from before new ACP started -> NOT working
            sid_stale = "zombie-cli-1"
            s = self._create_cli_session(sid_stale, [
                (0, 14, 3, _make_user_step("run", ts=int(t0 - 120))),
                (1, 132, 2, _make_tool_step("run_command", ts=int(t0 - 100))),
            ])
            s.read_db()
            s.updated = t0 - 100
            runner.STORE.board[sid_stale] = "mimub"
            folder_key = runner.AcpPool.key(runner.STORE.acp_folder(sid_stale))

            # No live ACP host for this board session -> host_dead_for_bg -> False
            self.assertFalse(s.working)

            # New ACP host started at t0 - 30 (after s.updated = t0 - 100) -> cutoff drops stale running
            new_acp = mock.MagicMock(kind="agy", cwd=folder_key, started=t0 - 30)
            new_acp.alive.return_value = True
            with mock.patch.dict(runner.ACP.by_folder, {folder_key: new_acp}):
                self.assertFalse(s.working)

            # Surviving ACP host started BEFORE s.updated (runner-only restart) -> STILL working!
            old_acp = mock.MagicMock(kind="agy", cwd=folder_key, started=t0 - 600)
            old_acp.alive.return_value = True
            with mock.patch.dict(runner.ACP.by_folder, {folder_key: old_acp}):
                self.assertTrue(s.working)

            # 2) Claude session with stale running tool after container restart -> NOT working
            csid = "zombie-claude-1"
            cs = runner.ClaudeSession(csid, runner.HOME, account="claude-code")
            cs.running = True
            cs.updated = t0 - 80
            runner.STORE.claude[csid] = {"cwd": runner.HOME, "created": t0 - 200}
            runner.STORE.sessions[csid] = cs
            # No live claude host -> False
            self.assertFalse(cs.working)
            # New claude host started after cs.updated -> False
            new_claude = mock.MagicMock(kind="claude", account="claude-code", cwd=runner.HOME, started=t0 - 20)
            new_claude.alive.return_value = True
            with mock.patch.dict(runner.CLAUDE.by_account, {"claude-code": new_claude}):
                self.assertFalse(cs.working)
            # Surviving claude host started before cs.updated -> True
            old_claude = mock.MagicMock(kind="claude", account="claude-code", cwd=runner.HOME, started=t0 - 500)
            old_claude.alive.return_value = True
            with mock.patch.dict(runner.CLAUDE.by_account, {"claude-code": old_claude}):
                self.assertTrue(cs.working)

            # 3) Unmanaged external terminal `cli` session (not in STORE.board, no ACP for its folder) -> stays working
            s_ext = runner.Session("ext-cli-1", "cli")
            s_ext.cwd = os.path.join(self.tmp.name, "other-folder")
            s_ext.running = True
            s_ext.updated = t0 - 100
            self.assertTrue(s_ext.working)

    def test_post_session_error_shows_visible_error_and_clears_on_next_user_step(self):
        sid = "err-sess-1"
        s = self._create_cli_session(sid, [(0, 14, 3, _make_user_step("hi", ts=100))])
        s.read_db()
        code, _, raw = self.request("POST", f"/v1/sessions/{sid}/error", {"text": "已停止自动续跑"})
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(raw)["ok"])
        items = s.items()
        self.assertTrue(any(it["kind"] == "error" and "已停止自动续跑" in it["text"] for it in items))
        # Once a new user step lands, the pending error clears automatically.
        s.user_steps += 1
        self.assertFalse(any(it["kind"] == "error" for it in s.items()))

    def test_prompt_suppresses_agy_restarted_error_when_manually_stopped(self):
        sid = "stop-race-1"
        s = self._create_cli_session(sid, [(0, 14, 3, _make_user_step("hi", ts=100))])
        s.read_db()
        s.loaded_in = runner.STORE.acp_key(sid)
        item = {"id": "live1", "kind": "user", "text": "go", "ts": runner.now(), "base": s.user_steps}
        s.sent["live1"] = [{"type": "text", "text": "go"}]
        s.pending.append(item)

        def prompt_then_stop_and_crash(method, params, timeout=None):
            s.stopped_at = runner.now()
            raise runner.AcpError("agy restarted")

        fake_rpc = mock.MagicMock()
        fake_rpc.call.side_effect = prompt_then_stop_and_crash
        with mock.patch.object(runner.STORE, "rpc", return_value=fake_rpc):
            runner.STORE._prompt(s, [item])
        self.assertFalse(any(p.get("kind") == "error" for p in s.pending))

    def test_acp_replaced_by_newer_runner_never_kills_agyhost(self):
        import agyhost
        import sys

        fake_engine = os.path.join(self.tmp.name, "fake_engine.py")
        with open(fake_engine, "w") as f:
            f.write(
                "import json, sys\n"
                "for line in sys.stdin:\n"
                "    m = json.loads(line)\n"
                "    if 'method' in m and 'id' in m:\n"
                "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': m['id'], 'result': {'ok': True}}) + '\\n')\n"
                "        sys.stdout.flush()\n"
            )
        sock_path = os.path.join(self.tmp.name, "host.sock")
        # An Acp that cannot reach the in-thread host spawns a real, detached agyhost on the patched socket, and
        # detach() leaves hosts running by design: kill whatever serves this socket when the test ends.
        self.addCleanup(subprocess.run, ["pkill", "-f", sock_path], check=False)
        host = agyhost.Host(self.tmp.name, sock_path, cmd=[sys.executable, fake_engine])
        host_thread = threading.Thread(target=host.run, daemon=True)
        host_thread.start()
        self.addCleanup(lambda: (host.proc and host.proc.terminate(), host_thread.join(5)))
        for _ in range(50):
            if os.path.exists(sock_path):
                break
            time.sleep(0.05)

        exits = []
        real_sleep = time.sleep
        acp1 = runner.Acp(lambda *_: None, lambda *_: {}, cwd=self.tmp.name)
        acp2 = runner.Acp(lambda *_: None, lambda *_: {}, cwd=self.tmp.name, adopted=True)
        self.addCleanup(acp1.detach)
        self.addCleanup(acp2.detach)
        with mock.patch.object(runner, "ACP_SOCKETS", self.tmp.name), \
             mock.patch.object(runner, "acp_socket", return_value=sock_path), \
             mock.patch.object(runner, "agy_started_offline", return_value=False), \
             mock.patch.object(runner.time, "sleep", side_effect=lambda s: None if s >= 5 else real_sleep(s)), \
             mock.patch.object(runner.STORE, "on_acp_exit", side_effect=lambda a: exits.append(a)):
            acp1.start()
            self.assertTrue(acp1.ready.wait(5))
            engine_pid = host.proc.pid
            self.assertEqual(acp1.pid, engine_pid)

            # A second runner connects to the same agyhost, displacing acp1.
            acp2.start()
            self.assertTrue(acp2.ready.wait(5))
            self.assertEqual(acp2.pid, engine_pid)

            for _ in range(50):
                if acp1._replaced:
                    break
                real_sleep(0.05)
            self.assertTrue(acp1._replaced)
            self.assertTrue(acp1.stopped)
            # The underlying engine process must stay alive with the exact same PID and no on_acp_exit fired.
            self.assertIsNone(host.proc.poll())
            self.assertEqual(host.proc.pid, engine_pid)
            self.assertEqual(exits, [])
            acp2.detach()

    def test_acp_detach_and_adopt_preserves_in_flight_prompt_and_clears_on_prompt_done(self):
        import agyhost
        import sys

        gate = os.path.join(self.tmp.name, "release_prompt")
        fake_engine = os.path.join(self.tmp.name, "fake_slow_engine.py")
        with open(fake_engine, "w") as f:
            f.write(
                "import json, os, sys, threading, time\n"
                f"GATE = {gate!r}\n"
                "def handle(m):\n"
                "    if m['method'] == 'session/prompt':\n"
                "        while not os.path.exists(GATE):\n"
                "            time.sleep(0.02)\n"
                "        res = {'stopReason': 'end_turn'}\n"
                "    elif m['method'] == 'session/load':\n"
                "        res = {'models': {'currentModelId': 'm1'}}\n"
                "    else:\n"
                "        res = {'ok': True}\n"
                "    sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': m['id'], 'result': res}) + '\\n')\n"
                "    sys.stdout.flush()\n"
                "for line in sys.stdin:\n"
                "    m = json.loads(line)\n"
                "    if 'method' in m and 'id' in m:\n"
                "        threading.Thread(target=handle, args=(m,), daemon=True).start()\n"
            )
        sock_path = os.path.join(self.tmp.name, "prompt.sock")
        self.addCleanup(subprocess.run, ["pkill", "-f", sock_path], check=False)  # see the test above
        host = agyhost.Host(self.tmp.name, sock_path, cmd=[sys.executable, fake_engine])
        host_thread = threading.Thread(target=host.run, daemon=True)
        host_thread.start()
        self.addCleanup(lambda: (
            os.path.isdir(self.tmp.name) and open(gate, "w").close(),
            host.proc and host.proc.terminate(),
            host_thread.join(5),
        ))
        for _ in range(50):
            if os.path.exists(sock_path):
                break
            time.sleep(0.05)

        sid = "survive-prompt-1"
        t0 = runner.now()
        # Session whose disk file only shows an older finished reply (step 15 DONE) before the new turn started.
        s = self._create_cli_session(sid, [
            (0, 14, 3, _make_user_step("prev", ts=int(t0 - 200))),
            (1, 15, 3, _make_planner_step(answer="prev answer", ts=int(t0 - 180))),
        ])
        s.cwd = self.tmp.name
        s.read_db()
        s.updated = t0 - 180
        runner.STORE.board[sid] = "worker1"
        folder_key = runner.AcpPool.key(self.tmp.name)

        exits = []
        real_sleep = time.sleep
        acp1 = runner.Acp(lambda *_: None, lambda *_: {}, cwd=folder_key)
        acp2 = runner.Acp(lambda *_: None, lambda *_: {}, cwd=folder_key, adopted=True)
        self.addCleanup(acp1.detach)
        self.addCleanup(acp2.detach)
        with mock.patch.object(runner, "ACP_SOCKETS", self.tmp.name), \
             mock.patch.object(runner, "acp_socket", return_value=sock_path), \
             mock.patch.object(runner, "agy_started_offline", return_value=False), \
             mock.patch.object(runner.time, "sleep", side_effect=lambda s: None if s >= 5 else real_sleep(s)), \
             mock.patch.object(runner.STORE, "on_acp_exit", side_effect=lambda a: exits.append(a)):
            acp1.start()
            self.assertTrue(acp1.ready.wait(5))
            engine_pid = host.proc.pid
            acp1.call("session/load", {"sessionId": sid, "cwd": folder_key})

            # Start an in-flight prompt, wait until agyhost records it, then detach acp1 (simulating runner restart).
            def run_prompt():
                try:
                    acp1.call("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": "go"}]})
                except runner.AcpError:
                    pass

            prompt_thread = threading.Thread(target=run_prompt, daemon=True)
            prompt_thread.start()
            for _ in range(100):
                with host.lock:
                    if sid in host._active_prompts():
                        break
                real_sleep(0.02)
            with host.lock:
                self.assertIn(sid, host._active_prompts())

            acp1.detach()
            real_sleep(0.1)
            self.assertIsNone(host.proc.poll())
            self.assertEqual(host.proc.pid, engine_pid)
            self.assertEqual(exits, [])

            # New runner adopts the surviving agyhost and sees the in-flight prompt immediately as working & busy.
            with mock.patch.dict(runner.ACP.by_folder, {folder_key: acp2}):
                acp2.start()
                self.assertTrue(acp2.ready.wait(5))
                self.assertEqual(acp2.pid, engine_pid)
                self.assertIsNotNone(acp2.active_prompt_since(sid))
                self.assertTrue(s.working)
                self.assertFalse(s.answered)
                self.assertTrue(s.busy)
                self.assertIn(sid, runner.STORE.board_state()["working"])

                # Once the engine finishes the inherited prompt, agyhost emits prompt_done and working clears.
                with open(gate, "w") as f:
                    f.write("go\n")
                for _ in range(100):
                    if acp2.active_prompt_since(sid) is None:
                        break
                    real_sleep(0.02)
                self.assertIsNone(acp2.active_prompt_since(sid))
                self.assertFalse(s.working)
                self.assertNotIn(sid, runner.STORE.board_state()["working"])
                acp2.detach()

    def test_acquire_runner_lock_blocks_overlapping_runner(self):
        with mock.patch.object(runner, "STATE", self.tmp.name), \
             mock.patch.object(runner, "PORT", 41120), \
             mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("RUNNER_NO_AGY", None)
            fd = runner._acquire_runner_lock(timeout=0.5)
            self.assertTrue(fd and fd is not False)
            try:
                second = runner._acquire_runner_lock(timeout=0.25)
                self.assertIs(second, False)
            finally:
                fd.close()
            third = runner._acquire_runner_lock(timeout=0.5)
            self.assertTrue(third and third is not False)
            third.close()

    def test_begin_shutdown_in_place_vs_full_container_stop(self):
        for full in (False, True):
            done = threading.Event()
            with mock.patch.object(runner, "_SHUTDOWN_STARTED", False), \
                 mock.patch.object(runner.ACP, "detach_all") as acp_detach, \
                 mock.patch.object(runner.CLAUDE, "detach_all") as claude_detach, \
                 mock.patch.object(runner.TELEMETRY, "flush") as tel_flush, \
                 mock.patch.object(runner.r2state, "ENABLED", True), \
                 mock.patch.object(runner.r2state, "run_before_exit") as before_exit, \
                 mock.patch.object(runner.r2state, "abort_waits") as abort_waits, \
                 mock.patch.object(runner.r2state, "flush") as r2_flush, \
                 mock.patch.object(runner.os, "_exit", side_effect=lambda _code: done.set()) as mock_exit:
                runner._begin_shutdown("SIGUSR1" if not full else "SIGTERM", full=full)
                self.assertTrue(done.wait(3))
                acp_detach.assert_called_once()
                claude_detach.assert_called_once()
                tel_flush.assert_called_once()
                mock_exit.assert_called_once_with(0)
                if full:
                    before_exit.assert_called_once()
                    abort_waits.assert_not_called()
                    r2_flush.assert_called_once_with(90)
                else:
                    before_exit.assert_not_called()
                    abort_waits.assert_called_once()
                    r2_flush.assert_called_once_with(8)

    def test_agy_account_never_silently_downgrades_when_config_missing(self):
        sid = "11111111-1111-1111-1111-111111111111"
        accts_file = os.path.join(self.tmp.name, "agy-accounts.json")
        with open(accts_file, "w") as f:
            json.dump([{"id": "antigravity", "name": "Agy 1"}], f)
        with mock.patch.object(runner.agyaccount, "ACCOUNTS_FILE", accts_file):
            runner.STORE.agy[sid] = {"account": "antigravity-2"}
            self.addCleanup(lambda: runner.STORE.agy.pop(sid, None))
            self.assertEqual(runner.STORE.agy_account_of(sid), "antigravity-2")
            real_pool = runner.AcpPool(lambda *_: None, lambda *_: {})
            with self.assertRaises(runner.AcpError):
                real_pool.get(self.tmp.name, account="antigravity-2")

    def test_agy_switch_back_restarts_stale_host_before_load(self):
        sid = "22222222-2222-2222-2222-222222222222"
        accts_file = os.path.join(self.tmp.name, "agy-accounts.json")
        shim = os.path.join(self.tmp.name, "shim2")
        with open(accts_file, "w") as f:
            json.dump([
                {"id": "antigravity", "name": "Agy 1"},
                {"id": "antigravity-2", "name": "Agy 2", "home": shim},
            ], f)

        class FakeAcp:
            def __init__(self, account, cwd, host_pid):
                self.account = account
                self.cwd = cwd
                self.host_pid = host_pid
                self.generation = 1
                self.stopped = False
                self._adopted = False
                self.started = 1.0
                self.ready = threading.Event()
                self.ready.set()
                self.lock = threading.Lock()
                self.adopted = {}
                self.touched_sessions = set()
                self.stale_sessions = set()
                self.restarts = 0
                self.calls = []

            def call(self, method, params, timeout=10):
                self.calls.append((method, params))
                return {}

            def restart(self):
                self.restarts += 1
                self.generation += 1
                self.host_pid += 1000
                self.stale_sessions.clear()
                self.touched_sessions.clear()
                self.ready.set()

        cwd = os.path.realpath(self.tmp.name)
        acp1 = FakeAcp("antigravity", cwd, 101)
        acp2 = FakeAcp("antigravity-2", cwd, 202)
        s = runner.Session(sid, "cli")
        s.cwd = cwd
        s.loaded_in = ("antigravity", cwd)

        agy_file = os.path.join(self.tmp.name, "agy.json")
        with mock.patch.object(runner.agyaccount, "ACCOUNTS_FILE", accts_file), \
             mock.patch.object(runner, "AGY_SESSIONS", agy_file), \
             mock.patch.dict(runner.ACP.by_folder, {("antigravity", cwd): acp1, ("antigravity-2", cwd): acp2}, clear=False):
            runner.STORE.sessions[sid] = s
            self.addCleanup(lambda: runner.STORE.sessions.pop(sid, None))
            self.addCleanup(lambda: runner.STORE.agy.pop(sid, None))
            # Turn 1 on A (pid 101)
            runner.STORE.record_agy_host(sid, acp1)
            self.assertFalse(runner.STORE.agy_host_is_stale(sid, acp1))
            # Switch A -> B: pid 101 becomes stale
            runner.STORE.switch_agy_account(s, "antigravity-2")
            self.assertTrue(runner.STORE.agy_host_is_stale(sid, acp1))
            self.assertFalse(runner.STORE.agy_host_is_stale(sid, acp2))
            # Turn 2 on B (pid 202)
            runner.STORE.record_agy_host(sid, acp2)
            # Switch B -> A: pid 202 also becomes stale; pid 101 is still stale!
            runner.STORE.switch_agy_account(s, "antigravity")
            self.assertTrue(runner.STORE.agy_host_is_stale(sid, acp1))
            # Loading back on A must restart acp1 (giving fresh host_pid 1101)
            runner.STORE._ensure_fresh_agy_host(s, acp1)
            self.assertEqual(acp1.restarts, 1)
            self.assertEqual(acp1.host_pid, 1101)
            self.assertFalse(runner.STORE.agy_host_is_stale(sid, acp1))
            # Verify persisted stale_hosts survives a runner restart (even if in-memory stale_sessions is empty)
            acp2.stale_sessions.clear()
            self.assertTrue(runner.STORE.agy_host_is_stale(sid, acp2))

    def test_switching_account_while_a_background_task_holds_the_prompt_is_busy_not_failed(self):
        # A background task keeps agy's session/prompt open (inflight) after the visible reply ended: the switch must
        # wait, and say so with Busy (503) so the board backs off and resends instead of failing or spinning.
        sid = "44444444-4444-4444-4444-444444444444"
        accts_file = os.path.join(self.tmp.name, "agy-accounts.json")
        with open(accts_file, "w") as f:
            json.dump([{"id": "antigravity", "name": "Agy 1"},
                       {"id": "antigravity-2", "name": "Agy 2", "home": os.path.join(self.tmp.name, "shim2")}], f)
        s = runner.Session(sid, "cli")
        s.cwd = os.path.realpath(self.tmp.name)
        s.inflight = 1
        with mock.patch.object(runner.agyaccount, "ACCOUNTS_FILE", accts_file), \
             mock.patch.object(runner, "AGY_SESSIONS", os.path.join(self.tmp.name, "agy.json")):
            runner.STORE.sessions[sid] = s
            self.addCleanup(lambda: runner.STORE.sessions.pop(sid, None))
            self.addCleanup(lambda: runner.STORE.agy.pop(sid, None))
            with self.assertRaises(runner.Busy):
                runner.STORE.switch_agy_account(s, "antigravity-2")
            self.assertEqual(runner.STORE.agy_account_of(sid), "antigravity")
            s.inflight = 0
            self.assertTrue(runner.STORE.switch_agy_account(s, "antigravity-2"))

    class _CronAcp:
        """An agy process as the departed-cron reaper sees it."""
        def __init__(self, account, cwd, started):
            self.account, self.cwd, self.started = account, cwd, started
            self.host_pid, self.pid, self.stopped, self.generation = 4242, 4243, False, 1
            self.lock = threading.Lock()
            self.ready = threading.Event()
            self.ready.set()
            self.touched_sessions, self.stale_sessions, self.departed, self.adopted = set(), set(), set(), {}
            self.restarts, self.calls = 0, []

        def call(self, method, params, timeout=10):
            self.calls.append(method)
            return {}

        def restart(self):
            self.restarts += 1

    @staticmethod
    def _cron_item(ts):
        return {"id": "c1", "kind": "tool", "ts": ts,
                "tool": {"name": "schedule", "status": "running", "args": '{"CronExpression": "*/5 * * * *", "IsDaemon": true}'}}

    def test_a_conversation_leaving_a_host_with_crons_gets_that_host_restarted_once_quiet(self):
        # app-bugs#152: session/close leaves a daemon cron running in the old agy process, which keeps writing the
        # conversation's SQLite next to the new process. The old process is restarted once nothing is at work in it.
        sid = "55555555-5555-5555-5555-555555555555"
        cwd = os.path.realpath(self.tmp.name)
        acp = self._CronAcp("antigravity", cwd, started=runner.now() - 600)
        s = runner.Session(sid, "cli")
        s.db_items = [self._cron_item(runner.now() - 300)]
        self.assertEqual(len(runner.STORE.leave_agy_host(s, acp, "account")), 1)
        self.assertEqual(acp.departed, {sid})
        key = ("antigravity", cwd)
        with mock.patch.dict(runner.ACP.by_folder, {key: acp}, clear=False):
            with mock.patch.object(runner.STORE, "folder_quiet", return_value=False):
                runner.ACP._evict()
            self.assertEqual(acp.restarts, 0)  # another conversation is at work in it: wait
            with mock.patch.object(runner.STORE, "folder_quiet", return_value=True):
                runner.ACP._evict()
            self.assertEqual((acp.restarts, acp.departed), (1, set()))
            with mock.patch.object(runner.STORE, "folder_quiet", return_value=True):
                runner.ACP._evict()
            self.assertEqual(acp.restarts, 1)
        # Nothing armed (or armed before this process started): nothing to evict.
        other = self._CronAcp("antigravity", cwd, started=runner.now())
        self.assertEqual(runner.STORE.leave_agy_host(s, other, "account"), [])
        self.assertEqual(other.departed, set())

    def test_an_archived_conversation_with_crons_in_a_host_counts_as_departed(self):
        sid = "66666666-6666-6666-6666-666666666666"
        acp = self._CronAcp("antigravity", os.path.realpath(self.tmp.name), started=runner.now() - 600)
        acp.touched_sessions.add(sid)
        s = runner.Session(sid, "cli")
        s.db_items = [self._cron_item(runner.now() - 60)]
        runner.STORE.sessions[sid] = s
        self.addCleanup(lambda: runner.STORE.sessions.pop(sid, None))
        self.assertEqual(runner.STORE.departed_crons(acp), set())
        with mock.patch.object(runner.Session, "archived", new_callable=mock.PropertyMock, return_value=True):
            self.assertEqual(runner.STORE.departed_crons(acp), {sid})

    def test_switching_account_marks_the_old_host_and_points_to_board_wakeups(self):
        sid = "77777777-7777-7777-7777-777777777777"
        cwd = os.path.realpath(self.tmp.name)
        accts_file = os.path.join(self.tmp.name, "agy-accounts.json")
        with open(accts_file, "w") as f:
            json.dump([{"id": "antigravity", "name": "Agy 1"},
                       {"id": "antigravity-2", "name": "Agy 2", "home": os.path.join(self.tmp.name, "shim2")}], f)
        old = self._CronAcp("antigravity", cwd, started=runner.now() - 600)
        s = runner.Session(sid, "cli")
        s.cwd = cwd
        s.loaded_in = ("antigravity", cwd)
        s.db_items = [self._cron_item(runner.now() - 120)]
        told = []
        with mock.patch.object(runner.agyaccount, "ACCOUNTS_FILE", accts_file), \
             mock.patch.object(runner, "AGY_SESSIONS", os.path.join(self.tmp.name, "agy.json")), \
             mock.patch.dict(runner.ACP.by_folder, {("antigravity", cwd): old}, clear=False), \
             mock.patch.object(runner.STORE, "_tell_schedules_ended", side_effect=lambda *a: told.append(a)):
            runner.STORE.sessions[sid] = s
            self.addCleanup(lambda: runner.STORE.sessions.pop(sid, None))
            self.addCleanup(lambda: runner.STORE.agy.pop(sid, None))
            self.assertTrue(runner.STORE.switch_agy_account(s, "antigravity-2"))
        self.assertEqual(old.departed, {sid})
        self.assertEqual(len(told), 1)
        self.assertEqual(told[0][2], "antigravity-2")

    def test_stale_agy_host_fails_closed_when_sibling_turn_busy(self):
        sid = "33333333-3333-3333-3333-333333333333"
        cwd = os.path.realpath(self.tmp.name)

        class BusyAcp:
            account = "antigravity"
            host_pid = 303
            generation = 1
            _adopted = False
            started = 1.0
            def __init__(self):
                self.cwd = cwd
                self.ready = threading.Event()
                self.ready.set()
                self.lock = threading.Lock()
                self.adopted = {}
                self.touched_sessions = set()
                self.stale_sessions = {sid}
                self.restarts = 0
            def restart(self):
                self.restarts += 1

        s = runner.Session(sid, "cli")
        s.cwd = cwd
        acp = BusyAcp()
        with mock.patch.object(runner.STORE, "_acp_other_in_turn", return_value=True), \
             mock.patch.object(runner.time, "monotonic", side_effect=[0.0, 61.0]):
            with self.assertRaises(runner.Busy):
                runner.STORE._ensure_fresh_agy_host(s, acp)
            self.assertEqual(acp.restarts, 0)

    def test_local_file_directory_chunks_and_archives(self):
        import zipfile
        base = os.path.join(self.tmp.name, "fv_test")
        sub = os.path.join(base, "sub")
        os.makedirs(sub, exist_ok=True)
        # Directory listing returns folders first, then files sorted by name.
        big_path = os.path.join(base, "big.log")
        lines = ["line-%05d %s\n" % (i, "x" * 60) for i in range(1, 301)]
        with open(big_path, "w", encoding="utf-8") as f:
            f.writelines(lines)
        listing = runner.local_file(base)
        self.assertTrue(listing["is_dir"])
        self.assertEqual([e["name"] for e in listing["entries"]], ["sub", "big.log"])
        self.assertTrue(listing["entries"][0]["is_dir"])

        # Chunked reading + tail reading preserves whole lines and 1-based line_start.
        first = runner.local_file(big_path, offset=0, limit=4096)
        self.assertTrue(first["has_more"])
        self.assertFalse(first["has_prev"])
        self.assertEqual(first["line_start"], 1)
        nxt = runner.local_file(big_path, offset=first["next_offset"], limit=4096)
        self.assertTrue(nxt["has_prev"])
        self.assertGreater(nxt["line_start"], 1)
        tail = runner.local_file(big_path, limit=4096, tail=True)
        self.assertTrue(tail["has_prev"])
        self.assertFalse(tail["has_more"])
        self.assertIn("line-00300", tail["text"])

        # Zip archive listing and single-member extraction.
        zpath = os.path.join(base, "bundle.zip")
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("notes/readme.md", "# Inside Zip\nHello")
            zf.writestr("data.csv", "a,b\n1,2\n")
        arch = runner.archive_info(zpath)
        self.assertTrue(arch["archive"])
        self.assertEqual([e["path"] for e in arch["entries"]], ["data.csv", "notes/readme.md"])
        member = runner.archive_info(zpath, member="notes/readme.md")
        self.assertEqual(member["text"], "# Inside Zip\nHello")
        self.assertFalse(member["binary"])
        with self.assertRaises(ValueError):
            runner.archive_info(zpath, member="../escape.txt")

