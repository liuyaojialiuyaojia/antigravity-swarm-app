import asyncio
import base64
import contextlib
import hashlib
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import link  # noqa: E402

class FakeSwarmd:
    """swarmd's side of the link's WebSocket: collects what the runner says, sends what a test tells it to."""

    def __init__(self):
        self.received = asyncio.Queue()
        self.writer = None

    async def serve(self, reader, writer):
        head = (await reader.readuntil(b"\r\n\r\n")).decode()
        key = next(line.split(": ", 1)[1] for line in head.split("\r\n") if line.lower().startswith("sec-websocket-key"))
        accept = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        writer.write(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: %s\r\n\r\n" % accept).encode())
        self.writer = writer
        try:
            while True:
                b0, b1 = await reader.readexactly(2)
                n = b1 & 0x7F
                if n == 126:
                    n = struct.unpack(">H", await reader.readexactly(2))[0]
                elif n == 127:
                    n = struct.unpack(">Q", await reader.readexactly(8))[0]
                mask = await reader.readexactly(4)
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(await reader.readexactly(n)))
                if data == b"ping":
                    self.send_text("pong")
                elif b0 & 0x0F == 1:
                    await self.received.put(json.loads(data))
        except (asyncio.IncompleteReadError, ConnectionError):
            pass

    def send_text(self, text):
        data = text.encode()
        n = len(data)
        head = bytes([0x81]) + (bytes([n]) if n < 126 else bytes([126]) + struct.pack(">H", n) if n < 65536 else bytes([127]) + struct.pack(">Q", n))
        self.writer.write(head + data)

    def send(self, message):
        self.send_text(json.dumps(message))

    async def until(self, kind, timeout=10):
        seen = []
        while True:
            message = await asyncio.wait_for(self.received.get(), timeout)
            seen.append(message)
            if message["type"] == kind:
                return message, seen


class Local(BaseHTTPRequestHandler):
    """The runner's own /v1 API."""
    def log_message(self, *args):
        pass

    looks = 0
    own = False  # a turn started from the app is running in h1
    late = False  # h1 already had a turn, and his new message reaches the transcript only after the first look
    own_error = None  # optional error item text emitted once h1 finishes
    next_session_id = "h1"  # id returned by POST /v1/sessions
    custom_items = None  # optional callable(sid, looks) -> (working, items)
    account = "claude-code"
    model_posts = []
    message_posts = []
    error_posts = []
    mcp_failed = None
    model_status = 200  # what POST /model answers

    def do_GET(self):
        if self.path.startswith("/v1/events"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for part in (b"retry: 2000\n: " + b" " * 64 + b"\n\n", b'data: {"n": 1}\n\n', b": ping\n\n", b'data: {"n": 2}\n\n'):
                self.wfile.write(part)
                self.wfile.flush()
                time.sleep(0.05)
            return
        if self.path == "/v1/board":
            self.send_response(200)
            self.end_headers()
            return self.wfile.write(json.dumps({"working": ["h1"] if Local.own and Local.looks < 3 else [], **({"mcp_failed": Local.mcp_failed} if Local.mcp_failed is not None else {})}).encode())
        if self.path == "/v1/meta":
            self.send_response(200)
            self.end_headers()
            return self.wfile.write(json.dumps({"models": [], "claudeModels": [{"id": "default"}, {"id": "haiku"}], "claudeModel": "default"}).encode())
        if self.path.startswith("/v1/sessions/"):
            sid = self.path.split("/v1/sessions/", 1)[1].split("?", 1)[0].split("/", 1)[0]
            # A conversation: at work for two looks, then resting with a tool step and an answer.
            Local.looks += 1
            if Local.custom_items is not None:
                working, items = Local.custom_items(sid, Local.looks)
            else:
                items = [{"id": "s1", "kind": "user", "text": "hi"}, {"id": "s2", "kind": "tool", "tool": {"name": "run", "summary": "ls"}},
                         {"id": "s3", "kind": "agent", "text": "done"}]
                if Local.late:
                    items = [{"id": "s0", "kind": "agent", "text": "draft ready"}] + items[:0 if Local.looks == 1 else Local.looks + 1]
                else:
                    items = items[:Local.looks + 1]
                if Local.own_error and Local.looks >= 3:
                    items = items + [{"id": "err1", "kind": "error", "text": Local.own_error, "live": True}]
                working = Local.looks < 3
            body = {"title": "T", "model": "m", "account": Local.account, "working": working, "items": items}
            self.send_response(200)
            self.end_headers()
            return self.wfile.write(json.dumps({"session": body}).encode())
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream" if self.path.startswith("/v1/events") else "application/json")
        self.end_headers()
        self.wfile.write(b"data: one\n\n" if self.path.startswith("/v1/events") else json.dumps({"path": self.path}).encode())

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/v1/sessions":
            Local.made = json.loads(body)
            self.send_response(200)
            self.end_headers()
            return self.wfile.write(json.dumps({"session": {"id": Local.next_session_id}}).encode())
        if self.path.endswith("/model"):
            data = json.loads(body)
            Local.model_posts.append((self.path, data))
            if Local.model_status != 200:
                self.send_response(Local.model_status)
                self.end_headers()
                return self.wfile.write(json.dumps({"error": "refused %d" % Local.model_status}).encode())
            if data.get("engine"):
                Local.account = data["engine"]
            self.send_response(200)
            self.end_headers()
            return self.wfile.write(b'{"ok": true}')
        if self.path.endswith("/messages"):
            Local.message_posts.append((self.path, json.loads(body)))
            self.send_response(202)
            self.end_headers()
            return self.wfile.write(b'{"ok": true}')
        if self.path.endswith("/error"):
            Local.error_posts.append((self.path, json.loads(body)))
            self.send_response(200)
            self.end_headers()
            return self.wfile.write(b'{"ok": true}')
        self.send_response(201)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"got": len(body), "type": self.headers["Content-Type"]}).encode())


class AskTest(unittest.TestCase):
    def test_a_connection_the_runner_does_not_take_yet_is_tried_again(self):
        # A listen queue that is full answers a connect with a reset on macOS; a runner restarting refuses it.
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        server = []

        def later():
            time.sleep(1.2)
            server.append(ThreadingHTTPServer(("127.0.0.1", port), Local))
            server[0].serve_forever()
        threading.Thread(target=later, daemon=True).start()
        self.addCleanup(setattr, link, "LOCAL", link.LOCAL)
        link.LOCAL = ("127.0.0.1", port)
        self.assertEqual(link.ask("GET", "/v1/meta")["claudeModel"], "default")
        server[0].shutdown()
        server[0].server_close()


class LinkTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.dir = tempfile.TemporaryDirectory()
        home = self.dir.name
        os.makedirs(os.path.join(home, ".config", "agentix"))
        with open(os.path.join(home, ".config", "agentix", "runner.key"), "w") as f:
            f.write("k\n")
        self.local = ThreadingHTTPServer(("127.0.0.1", 0), Local)
        threading.Thread(target=self.local.serve_forever, daemon=True).start()
        self.hub = FakeSwarmd()
        self.server = await asyncio.start_server(self.hub.serve, "127.0.0.1", 0)
        self.addCleanup(setattr, link.services, "ENABLED", link.services.ENABLED)
        self.addCleanup(setattr, link.services, "SUPERVISOR", link.services.SUPERVISOR)
        self.addCleanup(setattr, link.state, "ENABLED", link.state.ENABLED)
        link.services.ENABLED = False
        link.services.SUPERVISOR = None
        link.state.ENABLED = False
        link.HOME = home
        link.SWARMD = "ws://127.0.0.1:%d" % self.server.sockets[0].getsockname()[1]
        link.LOCAL = ("127.0.0.1", self.local.server_address[1])
        self.link = link.Link("box")
        self.task = asyncio.create_task(self.link.run())
        self.hello, _ = await self.hub.until("hello")

    async def asyncTearDown(self):
        self.link.halt()
        self.task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self.task
        self.server.close()
        self.local.shutdown()
        self.local.server_close()
        self.dir.cleanup()

    def start(self, turn, text, session_id=None, model="default"):
        self.hub.send({"type": "send", "agent": "a", "turn": turn, "engine": "claude-code", "cwd": self.dir.name, "model": model,
                       "session_id": session_id, "text": text})

    async def test_mcp_health_changes_reach_the_hub(self):
        with mock.patch.object(Local, "mcp_failed", ["h1"]):
            message, _ = await self.hub.until("mcp_health")
            self.assertEqual(message["mcp_failed"], ["h1"])
            Local.mcp_failed = []
            message, _ = await self.hub.until("mcp_health")
            self.assertEqual(message["mcp_failed"], [])

    async def test_hello_says_what_this_machine_offers(self):
        self.assertEqual(self.hello["engines"], {"claude-code": {"models": ["default", "haiku"], "default": "default"}})
        self.assertEqual(self.hello["busy"], [])
        self.assertEqual(self.hello["always_on"], sys.platform.startswith("linux"))

    async def test_handoff(self):
        self.assertFalse(self.hello["on_demand"])
        with mock.patch.object(link.os, "_exit") as exited, mock.patch.object(link.time, "sleep"):
            self.hub.send({"type": "handoff"})
            await self.hub.until("handed_off")
            for _ in range(50):
                if exited.called:
                    break
                await asyncio.sleep(0.02)
            exited.assert_called_once_with(0)

    async def test_a_turn_is_the_runners_conversation_reported_as_steps(self):
        Local.looks = 0
        self.start(1, "hi")
        end, seen = await self.hub.until("turn_end", 20)
        self.assertEqual((end["stop"], Local.made["agent"], Local.made["engine"]), ("end_turn", "a", "claude"))
        self.assertEqual(next(m for m in seen if m["type"] == "session")["session_id"], "h1")
        steps = {m["key"]: (m["role"], m.get("tool"), m["text"]) for m in seen if m["type"] == "step"}
        self.assertEqual(steps, {"h-h1:s2": ("tool", "run", "run\nls"), "h-h1:s3": ("assistant", None, "done")})

    async def test_spawned_peer_title_is_forwarded_without_legacy_swarm_fields(self):
        Local.looks = 0
        self.hub.send({"type": "send", "agent": "w", "turn": 1, "engine": "claude-code", "cwd": self.dir.name,
                       "model": "default", "session_id": None, "text": "brief", "by": "brief",
                       "worker": True, "swarm": "S-LEAD", "title": "置顶任务", "pinned": True})
        end, _ = await self.hub.until("turn_end", 20)
        self.assertEqual(end["stop"], "end_turn")
        self.assertIsNone(Local.made.get("worker"))
        self.assertIsNone(Local.made.get("swarm"))
        self.assertEqual(Local.made.get("title"), "置顶任务")
        self.assertIsNone(Local.made.get("pinned"))

    async def test_a_turn_whose_input_never_reached_the_runner_says_so(self):
        dead = socket.socket()
        dead.bind(("127.0.0.1", 0))
        port = dead.getsockname()[1]
        dead.close()  # nothing listens there: every connect is refused
        self.addCleanup(setattr, link, "LOCAL", link.LOCAL)
        self.addCleanup(setattr, link, "REACH", link.REACH)
        link.LOCAL, link.REACH = ("127.0.0.1", port), 1
        self.start(1, "hi")
        end, _ = await self.hub.until("turn_end", 20)
        self.assertEqual((end["stop"], end["undelivered"]), ("error", True))

    async def test_a_new_conversation_on_a_second_antigravity_account_starts_there(self):
        self.hub.send({"type": "send", "agent": "a", "turn": 1, "engine": "antigravity-2", "cwd": self.dir.name,
                       "model": "gemini-4-neon-high", "session_id": None, "text": "brief", "by": "brief"})
        await self.hub.until("turn_end", 20)
        self.assertEqual(Local.made.get("engine"), "antigravity-2")

    async def test_a_runner_busy_switching_accounts_is_tried_again_and_a_permanent_refusal_is_not(self):
        # 503: the conversation is still at work (a background task holds its prompt open); nothing was done.
        self.addCleanup(setattr, Local, "model_status", 200)
        Local.model_status = 503
        self.start(1, "hi", session_id="h1")
        end, _ = await self.hub.until("turn_end", 20)
        self.assertEqual((end["stop"], end["undelivered"]), ("error", True))
        # Anything else (an account this machine does not have) fails the same way every time: no resend.
        Local.model_status = 502
        self.start(2, "hi", session_id="h1")
        end, _ = await self.hub.until("turn_end", 20)
        self.assertEqual((end["stop"], end["undelivered"]), ("error", False))

    async def test_a_turn_started_from_the_app_is_reported_too(self):
        Local.looks, Local.own = 0, True
        self.addCleanup(setattr, Local, "own", False)
        end, seen = await self.hub.until("own_end", 20)
        self.assertEqual([m["type"] for m in seen][0], "own_turn")
        self.assertTrue(all(m["session_id"] == "h1" and "agent" not in m for m in seen))
        steps = {m["key"]: (m["role"], m["text"]) for m in seen if m["type"] == "step"}
        self.assertEqual(steps, {"h-h1:s1": ("user", "hi"), "h-h1:s2": ("tool", "run\nls"), "h-h1:s3": ("assistant", "done")})

    async def test_his_message_is_kept_when_it_reaches_the_transcript_after_the_turn_starts(self):
        Local.looks, Local.own, Local.late = 0, True, True
        self.addCleanup(setattr, Local, "own", False)
        self.addCleanup(setattr, Local, "late", False)
        _, seen = await self.hub.until("own_end", 20)
        steps = [(m["key"], m["role"]) for m in seen if m["type"] == "step"]
        self.assertEqual(steps, [("h-h1:s1", "user"), ("h-h1:s2", "tool"), ("h-h1:s3", "assistant")])

    async def test_step_keys_are_scoped_to_session_id(self):
        self.addCleanup(setattr, Local, "next_session_id", "h1")
        Local.looks, Local.next_session_id = 0, "h1"
        self.start(1, "hi")
        _, seen1 = await self.hub.until("turn_end", 20)
        keys1 = sorted(m["key"] for m in seen1 if m["type"] == "step")

        Local.looks, Local.next_session_id = 0, "h2"
        self.start(2, "hi")
        _, seen2 = await self.hub.until("turn_end", 20)
        keys2 = sorted(m["key"] for m in seen2 if m["type"] == "step")

        self.assertEqual(keys1, ["h-h1:s2", "h-h1:s3"])
        self.assertEqual(keys2, ["h-h2:s2", "h-h2:s3"])

    async def test_turn_captures_mid_turn_user_steer_without_duplicating_initial_prompt(self):
        self.addCleanup(setattr, Local, "custom_items", None)

        # 1) Direct prompt (by=None): initial user item matches m["text"] and is skipped, while a mid-turn app steer is kept.
        def direct_with_steer(sid, looks):
            items = [
                {"id": "live-1", "kind": "user", "text": "hi", "live": True} if looks == 1
                else {"id": "s1", "kind": "user", "text": "hi"},
                {"id": "s2", "kind": "tool", "tool": {"name": "run", "summary": "ls"}},
            ]
            if looks == 2:
                items.append({"id": "live-2", "kind": "user", "text": "wait, also check Y", "live": True})
            elif looks >= 3:
                items.append({"id": "s3", "kind": "user", "text": "wait, also check Y"})
                items.append({"id": "s4", "kind": "agent", "text": "checked both"})
            return looks < 3, items

        Local.looks, Local.custom_items = 0, direct_with_steer
        self.start(1, "hi")
        _, seen = await self.hub.until("turn_end", 20)
        steps = [(m["key"], m["role"], m["text"]) for m in seen if m["type"] == "step"]
        self.assertEqual(steps, [
            ("h-h1:s2", "tool", "run\nls"),
            ("h-h1:s3", "user", "wait, also check Y"),
            ("h-h1:s4", "assistant", "checked both"),
        ])

        # 2) Board wake (by="board"): initial prompt is kind="inbox", mid-turn steer is kind="user" and kept.
        def board_with_steer(sid, looks):
            items = [{"id": "s1", "kind": "inbox", "text": "board post"}]
            if looks >= 2:
                items.append({"id": "s2", "kind": "user", "text": "stop and pivot"})
                items.append({"id": "s3", "kind": "agent", "text": "pivoted"})
            return looks < 2, items

        Local.looks, Local.custom_items = 0, board_with_steer
        self.hub.send({"type": "send", "agent": "a", "turn": 2, "engine": "claude-code", "cwd": self.dir.name,
                       "model": "default", "session_id": None, "text": "board post", "by": "board"})
        _, seen2 = await self.hub.until("turn_end", 20)
        steps2 = [(m["key"], m["role"], m["text"]) for m in seen2 if m["type"] == "step"]
        self.assertEqual(steps2, [
            ("h-h1:s2", "user", "stop and pivot"),
            ("h-h1:s3", "assistant", "pivoted"),
        ])

    async def test_own_turn_keeps_user_prompt_when_agent_already_streaming_live_reply(self):
        self.addCleanup(setattr, Local, "own", False)
        self.addCleanup(setattr, Local, "custom_items", None)

        def streaming_on_first_look(sid, looks):
            items = [
                {"id": "s0", "kind": "agent", "text": "previous turn reply"},
                {"id": "s1", "kind": "user", "text": "fix this now"},
                {"id": "live-9", "kind": "agent", "text": "on it...", "live": True} if looks < 3
                else {"id": "s2", "kind": "agent", "text": "all fixed"},
            ]
            return looks < 3, items

        Local.looks, Local.own, Local.custom_items = 0, True, streaming_on_first_look
        _, seen = await self.hub.until("own_end", 20)
        steps = [(m["key"], m["role"], m["text"]) for m in seen if m["type"] == "step"]
        self.assertEqual(steps, [
            ("h-h1:s1", "user", "fix this now"),
            ("h-h1:s2", "assistant", "all fixed"),
        ])

    async def test_app_requests_are_carried_to_the_runner(self):
        self.hub.send({"type": "http", "id": 7, "method": "GET", "path": "/v1/sessions?x=1", "chunks": 0})
        head, _ = await self.hub.until("http_head")
        body, _ = await self.hub.until("http_body")
        await self.hub.until("http_end")
        self.assertEqual((head["id"], head["status"], head["headers"]["Content-Type"]), (7, 200, "application/json"))
        self.assertEqual(json.loads(base64.b64decode(body["data"])), {"path": "/v1/sessions?x=1"})
        self.hub.send({"type": "http", "id": 8, "method": "POST", "path": "/v1/asr/audio", "content_type": "application/octet-stream", "chunks": 2})
        self.hub.send({"type": "http_data", "id": 8, "data": base64.b64encode(b"ab").decode()})
        self.hub.send({"type": "http_data", "id": 8, "data": base64.b64encode(b"cde").decode()})
        head, _ = await self.hub.until("http_head")
        body, _ = await self.hub.until("http_body")
        self.assertEqual(head["status"], 201)
        self.assertEqual(json.loads(base64.b64decode(body["data"])), {"got": 5, "type": "application/octet-stream"})


    async def test_an_event_stream_goes_in_batches_without_its_keepalives(self):
        self.hub.send({"type": "http", "id": 9, "method": "GET", "path": "/v1/events?v=3", "chunks": 0})
        _, seen = await self.hub.until("http_end")
        bodies = [base64.b64decode(m["data"]) for m in seen if m["type"] == "http_body"]
        self.assertEqual(bodies, [b'data: {"n": 1}\n\ndata: {"n": 2}\n\n'])

    async def test_a_swarmd_that_inflates_gets_answers_deflated(self):
        """`z` on the request: every piece of the answer is deflated, and each event batch inflates on arrival."""
        self.hub.send({"type": "http", "id": 10, "method": "GET", "path": "/v1/sessions?x=2", "chunks": 0, "z": 1})
        _, seen = await self.hub.until("http_end")
        head = next(m for m in seen if m["type"] == "http_head")
        pieces = [m for m in seen if m["type"] == "http_body"]
        self.assertEqual((head["z"], {m["z"] for m in pieces}), (1, {1}))
        inflate = zlib.decompressobj(-15)
        self.assertEqual(json.loads(b"".join(inflate.decompress(base64.b64decode(m["data"])) for m in pieces)), {"path": "/v1/sessions?x=2"})
        self.hub.send({"type": "http", "id": 11, "method": "GET", "path": "/v1/events?v=3", "chunks": 0, "z": 1})
        _, seen = await self.hub.until("http_end")
        inflate = zlib.decompressobj(-15)
        batches = [inflate.decompress(base64.b64decode(m["data"])) for m in seen if m["type"] == "http_body"]
        self.assertEqual(batches[0], b'data: {"n": 1}\n\ndata: {"n": 2}\n\n')

    async def test_set_engine_and_turn_switch_claude_account_in_place(self):
        Local.model_posts = []
        Local.account = "claude-code"
        self.addCleanup(setattr, Local, "account", "claude-code")
        self.hub.send({"type": "set_engine", "session_id": "h1", "engine": "claude-code-2", "model": "haiku"})
        for _ in range(50):
            if Local.model_posts:
                break
            await asyncio.sleep(0.05)
        self.assertEqual(Local.model_posts, [("/v1/sessions/h1/model", {"engine": "claude-code-2", "model": "haiku", "lazy": True})])

        # Fallback at turn time when the session is still on the previous account (e.g. updated while busy).
        Local.model_posts = []
        Local.account = "claude-code"
        Local.looks = 0
        self.hub.send({"type": "send", "agent": "a", "turn": 2, "engine": "claude-code-2", "cwd": self.dir.name,
                       "model": "m", "session_id": "h1", "text": "continue"})
        end, _ = await self.hub.until("turn_end", 20)
        self.assertEqual(end["stop"], "end_turn")
        self.assertEqual(Local.model_posts, [("/v1/sessions/h1/model", {"model": "m", "engine": "claude-code-2"})])

    async def test_environment_config_push_triggers_coalesced_bootstrap_refresh(self):
        runs_file = os.path.join(self.dir.name, "runs.log")
        gate_file = os.path.join(self.dir.name, "gate")
        started_file = os.path.join(self.dir.name, "started")
        script = os.path.join(self.dir.name, "fake_bootstrap.py")
        with open(script, "w") as f:
            f.write(
                "import os, sys, time\n"
                f"runs, gate, started = {runs_file!r}, {gate_file!r}, {started_file!r}\n"
                "first = not os.path.exists(started)\n"
                "open(started, 'a').write('1\\n')\n"
                "if first:\n"
                "    deadline = time.monotonic() + 5\n"
                "    while not os.path.exists(gate) and time.monotonic() < deadline:\n"
                "        time.sleep(0.02)\n"
                "open(runs, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
                "print('aligned')\n"
            )
        self.addCleanup(setattr, link, "BOOTSTRAP", link.BOOTSTRAP)
        link.BOOTSTRAP = script

        # Non-environment configs are ignored.
        self.hub.send({"type": "config", "name": "other", "version": 1})
        await asyncio.sleep(0.1)
        self.assertFalse(os.path.exists(started_file))

        # Burst of environment pushes while the first run is in progress collapses into one follow-up run.
        self.hub.send({"type": "config", "name": "environment", "version": 2})
        for _ in range(100):
            if os.path.exists(started_file):
                break
            await asyncio.sleep(0.02)
        self.assertTrue(os.path.exists(started_file))
        self.hub.send({"type": "config", "name": "environment", "version": 3})
        self.hub.send({"type": "config", "name": "environment", "version": 4})
        self.hub.send({"type": "config", "name": "environment", "version": 5})
        await asyncio.sleep(0.1)
        # First run is still blocked on gate; no concurrent second run started yet.
        with open(started_file) as f:
            self.assertEqual(len(f.read().splitlines()), 1)

        with open(gate_file, "w") as f:
            f.write("go\n")
        for _ in range(150):
            if os.path.exists(runs_file) and len(open(runs_file).read().splitlines()) >= 2:
                break
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.1)
        with open(runs_file) as f:
            lines = f.read().splitlines()
        self.assertEqual(lines, ["--refresh", "--refresh"])

    async def test_environment_config_push_noop_without_bootstrap(self):
        self.addCleanup(setattr, link, "BOOTSTRAP", link.BOOTSTRAP)
        link.BOOTSTRAP = os.path.join(self.dir.name, "missing_bootstrap.py")
        with mock.patch.object(link.subprocess, "run") as run_mock:
            self.hub.send({"type": "config", "name": "environment", "version": 9})
            await asyncio.sleep(0.1)
            run_mock.assert_not_called()

    async def test_own_turn_reports_agy_restarted_error_in_own_end(self):
        Local.looks, Local.own, Local.own_error = 0, True, "agy restarted"
        self.addCleanup(setattr, Local, "own", False)
        self.addCleanup(setattr, Local, "own_error", None)
        end, _ = await self.hub.until("own_end", 20)
        self.assertEqual(end["session_id"], "h1")
        self.assertEqual(end.get("stop"), "error")
        self.assertEqual(end.get("error"), "agy restarted")

    async def test_an_error_the_retry_answered_does_not_fail_the_turn(self):
        # app-bugs#178: agy wrote attempt 1's error while working, retried, and answered; the runner then drops the error.
        self.addCleanup(setattr, Local, "custom_items", None)

        def retried(sid, looks):
            items = [{"id": "s1", "kind": "inbox", "text": "board post"}]
            if looks in (2, 3):
                items.append({"id": "s2", "kind": "error", "text": "API error (attempt 1): EOF"})
            if looks >= 4:
                items.append({"id": "s4", "kind": "agent", "text": "done"})
            return looks < 5, items

        Local.looks, Local.custom_items = 0, retried
        self.hub.send({"type": "send", "agent": "a", "turn": 1, "engine": "claude-code", "cwd": self.dir.name,
                       "model": "default", "session_id": None, "text": "board post", "by": "board"})
        end, seen = await self.hub.until("turn_end", 30)
        self.assertEqual((end["stop"], end["error"]), ("end_turn", None))
        self.assertEqual([(m["key"], m["text"]) for m in seen if m["type"] == "step"], [("h-h1:s4", "done")])

    async def test_reply_promoted_from_commentary_reaches_board_once(self):
        self.addCleanup(setattr, Local, "custom_items", None)

        def transcript(sid, looks):
            active = looks < 4
            return active, [
                {"id": "s1", "kind": "inbox", "text": "board post"},
                {"id": "s2", "kind": "commentary", "text": "Checking"},
                {"id": "s3", "kind": "commentary" if active else "agent", "text": "Done"},
            ]

        Local.looks, Local.custom_items = 0, transcript
        self.start(1, "hi")
        end, seen = await self.hub.until("turn_end", 30)
        self.assertEqual(end["stop"], "end_turn")
        self.assertEqual([(m["key"], m["text"]) for m in seen if m["type"] == "step"], [("h-h1:s3", "Done")])

    async def test_an_error_seen_in_a_rest_between_attempts_does_not_fail_the_turn(self):
        self.addCleanup(setattr, Local, "custom_items", None)

        def paused(sid, looks):
            items = [{"id": "s1", "kind": "inbox", "text": "board post"}]
            if 6 <= looks <= 8:  # agy rested for a look or two between attempt 1 and attempt 2
                items.append({"id": "s2", "kind": "error", "text": "API error (attempt 1): EOF"})
            if looks >= 9:
                items.append({"id": "s4", "kind": "agent", "text": "NO_REPLY"})
            return not (6 <= looks <= 7 or looks >= 10), items

        Local.looks, Local.custom_items = 0, paused
        self.hub.send({"type": "send", "agent": "a", "turn": 1, "engine": "claude-code", "cwd": self.dir.name,
                       "model": "default", "session_id": None, "text": "board post", "by": "board"})
        end, _ = await self.hub.until("turn_end", 30)
        self.assertEqual((end["stop"], end["error"]), ("end_turn", None))

    async def test_an_error_still_there_at_rest_fails_the_turn(self):
        self.addCleanup(setattr, Local, "custom_items", None)

        def failed(sid, looks):
            items = [{"id": "s1", "kind": "inbox", "text": "board post"}]
            if looks >= 2:
                items.append({"id": "s2", "kind": "error", "text": "API error (attempt 1): EOF"})
            if looks >= 3:
                items.append({"id": "s3", "kind": "error", "text": "API error (attempt 2): EOF"})
            return looks < 4, items

        Local.looks, Local.custom_items = 0, failed
        self.hub.send({"type": "send", "agent": "a", "turn": 1, "engine": "claude-code", "cwd": self.dir.name,
                       "model": "default", "session_id": None, "text": "board post", "by": "board"})
        end, _ = await self.hub.until("turn_end", 30)
        self.assertEqual((end["stop"], end["error"]), ("error", "API error (attempt 2): EOF"))

    async def test_error_message_from_swarmd_posts_to_session_error(self):
        Local.error_posts.clear()
        self.hub.send({"type": "error", "session": "h1", "text": "已停止自动续跑"})
        for _ in range(50):
            if Local.error_posts:
                break
            await asyncio.sleep(0.02)
        self.assertEqual(Local.error_posts, [("/v1/sessions/h1/error", {"text": "已停止自动续跑"})])

    async def test_hello_adopts_currently_working_sessions_into_own(self):
        fresh = link.Link("box")
        loop = asyncio.get_running_loop()
        fresh.wake = asyncio.Event()
        started = []

        def fake_ask(method, path, body=None):
            if path == "/v1/meta":
                return {"models": [], "claudeModels": [{"id": "default"}], "claudeModel": "default"}
            if path == "/v1/board":
                return {"working": ["surviving-1"], "groups": ["g-stale", "g-live"], "mcp_failed": ["lost"]}
            return {}

        with mock.patch.object(link, "ask", side_effect=fake_ask), \
             mock.patch.object(fresh, "own_turn", side_effect=lambda sid, lp: started.append(sid)):
            hello = fresh.hello(loop)
            for _ in range(50):
                if started:
                    break
                await asyncio.sleep(0.01)
        self.assertEqual(hello["mcp_failed"], ["lost"])
        self.assertEqual(hello["own"], ["surviving-1"])
        self.assertNotIn("groups", hello)
        self.assertEqual(started, ["surviving-1"])

    async def test_legacy_swarm_snapshots_are_ignored(self):
        applied = []

        def fake_show(m, path="/v1/board"):
            applied.append((path, m.get("session")))

        with mock.patch.object(self.link, "show", side_effect=fake_show):
            self.hub.send({"type": "swarm", "session": "g-live", "members": [{"name": "w1", "session": "s1"}]})
            self.hub.send({"type": "archived", "sessions": ["s-old"]})
            await asyncio.sleep(0.15)
        self.assertEqual(applied, [])

    async def test_halt_silences_inflight_follow_without_reporting_error(self):
        # During SIGUSR1 runner shutdown, link.halt() must stop in-flight follow() immediately without sending
        # turn_end, own_end, error steps, or queueing state.save() even if the local runner returns errors/idle.
        self.addCleanup(setattr, Local, "custom_items", None)
        polling = threading.Event()
        poisoned = threading.Event()

        def working_then_poisoned(sid, looks):
            polling.set()
            if poisoned.is_set():
                return False, [{"id": "s1", "kind": "inbox", "text": "go"},
                               {"id": "s2", "kind": "error", "text": "agy restarted"}]
            return True, [{"id": "s1", "kind": "inbox", "text": "go"}]

        Local.looks, Local.custom_items = 0, working_then_poisoned
        saved = []
        with mock.patch.object(link.state, "save", side_effect=lambda sid: saved.append(sid)):
            self.hub.send({"type": "send", "agent": "a", "turn": 1, "engine": "claude-code", "cwd": self.dir.name,
                           "model": "default", "session_id": None, "text": "go", "by": "board"})
            await self.hub.until("session", 10)
            for _ in range(50):
                if polling.is_set():
                    break
                await asyncio.sleep(0.05)
            self.assertTrue(polling.is_set())

            # Halt link, then flip Local to return a fake "agy restarted" error + working=False.
            self.link.halt()
            poisoned.set()
            self.link.out({"type": "turn_end", "agent": "a", "turn": 1, "stop": "error", "error": "agy restarted"})
            await asyncio.sleep(0.3)

            # Drain anything queued on FakeSwarmd: no turn_end, no own_end, no error step, no state.save.
            leaked = []
            while not self.hub.received.empty():
                leaked.append(self.hub.received.get_nowait())
            self.assertFalse(any(m.get("type") in ("turn_end", "own_end") for m in leaked), leaked)
            self.assertFalse(any(m.get("type") == "step" and "agy restarted" in (m.get("text") or "") for m in leaked), leaked)
            self.assertEqual(saved, [])
            self.assertEqual(self.link.backlog, [])

    async def test_compact_at_forwarded_on_new_and_existing_session_turns(self):
        Local.made = None
        Local.message_posts = []
        # New session turn carries compact_at in POST /v1/sessions.
        self.hub.send({
            "type": "send", "agent": "w1", "turn": 1, "engine": "claude-code", "model": "haiku",
            "cwd": self.dir.name, "session_id": None, "text": "hello", "compact_at": 400000, "roles": ["worker"], "role_version": 3,
        })
        end1, _ = await self.hub.until("turn_end", timeout=15)
        self.assertEqual(end1["agent"], "w1")
        self.assertEqual((Local.made or {}).get("compact_at"), 400000)

        self.assertEqual(Local.made["roles"], ["worker"])
        self.assertEqual(Local.made["role_version"], 3)
        # Existing session turn carries compact_at in POST /v1/sessions/<sid>/messages (including 0 to clear).
        Local.looks = 0
        self.hub.send({
            "type": "send", "agent": "w1", "turn": 2, "engine": "claude-code", "model": "haiku",
            "cwd": self.dir.name, "session_id": "h1", "text": "again", "compact_at": 0, "roles": [], "role_version": 4,
        })
        end2, _ = await self.hub.until("turn_end", timeout=15)
        self.assertEqual((end2["agent"], end2["turn"]), ("w1", 2))
        self.assertTrue(any(path == "/v1/sessions/h1/messages" and data.get("compact_at") == 0 and data.get("roles") == [] and data.get("role_version") == 4 for path, data in Local.message_posts))

    async def test_codex_engine_forwarded_on_new_and_existing_sessions(self):
        # Regression for app-bugs#378: spawn(..., model="codex/...") sent engine="codex" (or "codex-2")
        # and link.py dropped it to None, causing runner.new_session to silently fall back to Antigravity.
        for eng in ("codex", "codex-2"):
            Local.made = None
            Local.looks = 0
            self.hub.send({
                "type": "send", "agent": "cx-" + eng, "turn": 1, "engine": eng, "model": "gpt-6.3-astra@high",
                "cwd": self.dir.name, "session_id": None, "text": "hello codex", "by": "board",
            })
            end, _ = await self.hub.until("turn_end", timeout=15)
            self.assertEqual((end["agent"], end["turn"]), ("cx-" + eng, 1))
            self.assertEqual((Local.made or {}).get("engine"), eng)
            self.assertEqual((Local.made or {}).get("model"), "gpt-6.3-astra@high")

        # Existing session switching Codex accounts must also include engine in POST /model.
        Local.account = "codex"
        Local.model_posts.clear()
        Local.looks = 0
        self.hub.send({
            "type": "send", "agent": "cx-codex", "turn": 2, "engine": "codex-2", "model": "m",
            "cwd": self.dir.name, "session_id": "h1", "text": "follow up", "by": "board",
        })
        end2, _ = await self.hub.until("turn_end", timeout=15)
        self.assertEqual((end2["agent"], end2["turn"]), ("cx-codex", 2))
        self.assertIn(("/v1/sessions/h1/model", {"model": "m", "engine": "codex-2"}), Local.model_posts)

    async def test_connect_sends_hello_without_blocking_catch_up_and_supports_in_place_fast_path(self):
        # 1) Cold start: restore() runs once before connect, and NO synchronous catch_up() runs between
        #    Socket.connect() and hello/_receive().
        order = []
        cold_link = link.Link("mac")
        self.addCleanup(cold_link.halt)

        orig_connect = link.Socket.connect

        async def traced_connect(url, key):
            order.append("connect")
            return await orig_connect(url, key)

        with mock.patch.object(link.state, "consume_in_place_restart", return_value=(False, [])), \
             mock.patch.object(link.state, "restore", side_effect=lambda: order.append("restore")), \
             mock.patch.object(link.state, "catch_up", side_effect=lambda: order.append("catch_up")) as catch_up, \
             mock.patch.object(link.Socket, "connect", side_effect=traced_connect):
            hub2 = FakeSwarmd()
            srv2 = await asyncio.start_server(hub2.serve, "127.0.0.1", 0)
            self.addCleanup(srv2.close)
            with mock.patch.object(link, "SWARMD", "ws://127.0.0.1:%d" % srv2.sockets[0].getsockname()[1]):
                t = asyncio.create_task(cold_link.run())
                hello, _ = await hub2.until("hello", timeout=10)
                order.append("hello_received")
                cold_link.halt()
                t.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await t
        self.assertEqual(hello["type"], "hello")
        self.assertEqual(order, ["restore", "connect", "hello_received"])
        catch_up.assert_not_called()

        # 2) In-place SIGUSR1 restart: skips blocking restore() and catch_up(), sends hello immediately.
        order2 = []
        fast_link = link.Link("mac")
        self.addCleanup(fast_link.halt)

        async def traced_connect2(url, key):
            order2.append("connect")
            return await orig_connect(url, key)

        with mock.patch.object(link.state, "consume_in_place_restart", return_value=(True, ["s1"])), \
             mock.patch.object(link.state, "skip_restore_in_place", side_effect=lambda p: order2.append(("skip_restore", p))), \
             mock.patch.object(link.state, "restore", side_effect=lambda: order2.append("restore")) as restore_mock, \
             mock.patch.object(link.state, "catch_up", side_effect=lambda: order2.append("catch_up")) as catch_up2, \
             mock.patch.object(link.Socket, "connect", side_effect=traced_connect2):
            hub3 = FakeSwarmd()
            srv3 = await asyncio.start_server(hub3.serve, "127.0.0.1", 0)
            self.addCleanup(srv3.close)
            with mock.patch.object(link, "SWARMD", "ws://127.0.0.1:%d" % srv3.sockets[0].getsockname()[1]):
                t2 = asyncio.create_task(fast_link.run())
                hello2, _ = await hub3.until("hello", timeout=10)
                order2.append("hello_received")
                fast_link.halt()
                t2.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await t2
        self.assertEqual(hello2["type"], "hello")
        self.assertEqual(order2, [("skip_restore", ["s1"]), "connect", "hello_received"])
        restore_mock.assert_not_called()
        catch_up2.assert_not_called()

        # 3) After a 409 fallback handoff refusal, once connect succeeds, hello is sent FIRST and catch_up
        #    runs asynchronously in the background (never blocking the half-open socket).
        catch_up_done = threading.Event()
        attempts = [0]
        handoff_link = link.Link("mac")
        self.addCleanup(handoff_link.halt)

        async def flaky_connect(url, key):
            attempts[0] += 1
            if attempts[0] == 1:
                raise ConnectionError("swarmd refused: HTTP/1.1 409 Conflict")
            return await orig_connect(url, key)

        orig_sleep = asyncio.sleep

        async def fast_sleep(secs):
            await orig_sleep(0.02 if secs >= 1 else secs)

        with mock.patch.object(link.state, "consume_in_place_restart", return_value=(False, [])), \
             mock.patch.object(link.state, "restore"), \
             mock.patch.object(link.state, "catch_up", side_effect=lambda: catch_up_done.set()), \
             mock.patch.object(link.Socket, "connect", side_effect=flaky_connect), \
             mock.patch.object(link.asyncio, "sleep", side_effect=fast_sleep):
            hub4 = FakeSwarmd()
            srv4 = await asyncio.start_server(hub4.serve, "127.0.0.1", 0)
            self.addCleanup(srv4.close)
            with mock.patch.object(link, "SWARMD", "ws://127.0.0.1:%d" % srv4.sockets[0].getsockname()[1]):
                t3 = asyncio.create_task(handoff_link.run())
                hello3, _ = await hub4.until("hello", timeout=10)
                self.assertEqual(hello3["type"], "hello")
                self.assertTrue(catch_up_done.wait(3))
                handoff_link.halt()
                t3.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await t3


class ProxyTest(unittest.TestCase):
    def test_proxy_for_follows_env_and_no_proxy(self):
        env = {"https_proxy": "http://127.0.0.1:7890", "no_proxy": "localhost,.corp.example"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(link.proxy_for("hub.test"), ("127.0.0.1", 7890))
            self.assertIsNone(link.proxy_for("km.corp.example"))
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(link.proxy_for("hub.test"))

    def test_tunnel_speaks_connect(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        got = []

        def proxy():
            c, _ = srv.accept()
            got.append(c.recv(4096))
            c.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
            got.append(c.recv(4096))
            c.close()

        t = threading.Thread(target=proxy)
        t.start()
        sock = link.tunnel(srv.getsockname(), "hub.test", 443)
        sock.sendall(b"hello")
        t.join(5)
        sock.close()
        srv.close()
        self.assertTrue(got[0].startswith(b"CONNECT hub.test:443 HTTP/1.1\r\n"))
        self.assertEqual(got[1], b"hello")

    def test_fire_ask_ignores_not_found(self):
        with mock.patch.object(link, "ask", side_effect=RuntimeError("not found")), \
             mock.patch.object(link, "log") as log_mock:
            link._fire_ask("POST", "/v1/sessions/old/organize", {"archived": True})
            log_mock.assert_not_called()


class TurnCancelRaceTest(unittest.TestCase):
    def test_cancel_during_get_skips_message_send_and_follow(self):
        ln = link.Link("box")
        turn = link.Turn("s-existing")
        ln.turns["a"] = turn
        out_msgs = []
        calls = []

        def fake_ask(method, path, body=None, timeout=None):
            calls.append((method, path))
            if method == "GET" and path.startswith("/v1/sessions/s-existing"):
                # Archive/cancel arrives while GET is in flight
                turn.cancelled = True
                return {"session": {"id": "s-existing", "items": [], "model": "opus", "account": "claude-code"}}
            raise AssertionError(f"unexpected call after cancel: {method} {path}")

        class _Loop:
            def call_soon_threadsafe(self, fn, *args):
                fn(*args)

        with mock.patch.object(link, "ask", side_effect=fake_ask), \
             mock.patch.object(ln, "follow", side_effect=AssertionError("follow must not run")), \
             mock.patch.object(ln, "out", side_effect=out_msgs.append), \
             mock.patch.object(link.state, "save"):
            ln.turn({"agent": "a", "turn": 3, "engine": "claude-code", "cwd": "/tmp", "model": "opus",
                     "session_id": "s-existing", "text": "hello"}, turn, _Loop())

        self.assertEqual(calls, [("GET", "/v1/sessions/s-existing?limit=40&follow=1")])
        end = next(m for m in out_msgs if m.get("type") == "turn_end")
        self.assertEqual(end["stop"], "cancelled")

    def test_cancel_during_delayed_session_create_cancels_created_sid_and_skips_binding(self):
        ln = link.Link("box")
        turn = link.Turn(None)
        ln.turns["a"] = turn
        out_msgs = []
        cancels = []

        def fake_ask(method, path, body=None, timeout=None):
            if method == "POST" and path == "/v1/sessions":
                # Archive/cancel arrives while POST /v1/sessions is still creating the session
                turn.cancelled = True
                return {"session": {"id": "s-delayed-1"}}
            raise AssertionError(f"unexpected ask: {method} {path}")

        def fake_fire(method, path, body=None):
            cancels.append((method, path))

        class _Loop:
            def call_soon_threadsafe(self, fn, *args):
                fn(*args)

        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(link, "ask", side_effect=fake_ask), \
             mock.patch.object(link, "_fire_ask", side_effect=fake_fire), \
             mock.patch.object(ln, "follow", side_effect=AssertionError("follow must not run")), \
             mock.patch.object(ln, "out", side_effect=out_msgs.append), \
             mock.patch.object(link.state, "save"):
            ln.turn({"agent": "a", "turn": 1, "engine": "claude-code", "cwd": tmp, "model": "opus",
                     "session_id": None, "text": "first turn"}, turn, _Loop())

        self.assertEqual(cancels, [("POST", "/v1/sessions/s-delayed-1/cancel")])
        self.assertFalse(any(m.get("type") == "session" for m in out_msgs))
        end = next(m for m in out_msgs if m.get("type") == "turn_end")
        self.assertEqual(end["stop"], "cancelled")

    def test_busy_exception_after_cancel_reports_cancelled_not_undelivered(self):
        ln = link.Link("box")
        turn = link.Turn("s-old")
        ln.turns["a"] = turn
        out_msgs = []

        def fake_ask(method, path, body=None, timeout=None):
            if method == "GET":
                return {"session": {"id": "s-old", "items": [], "model": "opus", "account": "claude-code"}}
            if method == "POST" and path.endswith("/messages"):
                # Stop/cancel arrives while recycle_on_wake fails with 503 Busy
                turn.cancelled = True
                raise link.Busy("Conversation changed during idle handoff.")
            raise AssertionError(f"unexpected ask: {method} {path}")

        class _Loop:
            def call_soon_threadsafe(self, fn, *args):
                fn(*args)

        with mock.patch.object(link, "ask", side_effect=fake_ask), \
             mock.patch.object(ln, "out", side_effect=out_msgs.append), \
             mock.patch.object(link.state, "save"):
            ln.turn({"agent": "a", "turn": 1, "engine": "claude-code", "cwd": "/tmp", "model": "opus",
                     "session_id": "s-old", "text": "do work", "idle_hint": {"agent": "a", "force": True}}, turn, _Loop())

        end = next(m for m in out_msgs if m.get("type") == "turn_end")
        self.assertEqual(end["stop"], "cancelled")
        self.assertFalse(end["undelivered"])

    def test_turn_end_waits_for_async_cancel_thread_so_old_cancel_cannot_outrun_next_turn(self):
        # Event-loop serialized cancel tracking: tests both a slow cancel AND a second cancel arriving
        # right before end executes on the event loop; turn_end must not fire until every cancel finishes.
        loop = asyncio.new_event_loop()
        self.addCleanup(loop.close)
        ln = link.Link("box")
        turn = link.Turn("s-shared")
        ln.turns["a"] = turn
        events = []
        cancel1_started = threading.Event()
        release_cancel1 = threading.Event()
        cancel2_started = threading.Event()
        release_cancel2 = threading.Event()
        turn_done = threading.Event()
        cancel_calls = [0]

        def fake_fire_ask(method, path, body=None):
            cancel_calls[0] += 1
            idx = cancel_calls[0]
            if idx == 1:
                cancel1_started.set()
                release_cancel1.wait(5)
                events.append("cancel1_done")
            else:
                cancel2_started.set()
                release_cancel2.wait(5)
                events.append("cancel2_done")

        def fake_ask(method, path, body=None, timeout=None):
            if method == "GET":
                # Cancel arrives via event loop while GET is in flight
                loop.call_soon_threadsafe(ln._cancel_turn, turn, loop)
                cancel1_started.wait(5)
                return {"session": {"id": "s-shared", "items": [], "model": "opus", "account": "claude-code"}}
            raise AssertionError(f"unexpected ask: {method} {path}")

        def record_out(msg):
            if msg.get("type") == "turn_end":
                events.append("turn_end")
                turn_done.set()

        loop_thread = threading.Thread(target=loop.run_forever, daemon=True)
        loop_thread.start()
        self.addCleanup(lambda: (loop.call_soon_threadsafe(loop.stop), loop_thread.join(5)))

        with mock.patch.object(link, "ask", side_effect=fake_ask), \
             mock.patch.object(link, "_fire_ask", side_effect=fake_fire_ask), \
             mock.patch.object(ln, "out", side_effect=record_out), \
             mock.patch.object(link.state, "save"):
            worker = threading.Thread(
                target=ln.turn,
                args=({"agent": "a", "turn": 1, "engine": "claude-code", "cwd": "/tmp", "model": "opus",
                       "session_id": "s-shared", "text": "old"}, turn, loop),
                daemon=True,
            )
            worker.start()
            self.assertTrue(cancel1_started.wait(5))
            worker.join(5)
            # Worker thread finished and registered finish_cb, yet turn_end must NOT fire while cancel1 is pending
            self.assertFalse(turn_done.wait(0.15))
            # A second cancel arrives while finish_cb is pending -> must also be waited on before turn_end
            loop.call_soon_threadsafe(ln._cancel_turn, turn, loop)
            self.assertTrue(cancel2_started.wait(5))
            release_cancel1.set()
            self.assertFalse(turn_done.wait(0.15))
            release_cancel2.set()
            self.assertTrue(turn_done.wait(5))

        self.assertEqual(events, ["cancel1_done", "cancel2_done", "turn_end"])
        self.assertNotIn("a", ln.turns)
        self.assertTrue(turn.finished)

    def test_slow_cancel_over_5s_still_blocks_turn_end_without_false_timeout(self):
        # Verify there is no arbitrary 5s timeout releasing turn_end while a cancel request is still running.
        loop = asyncio.new_event_loop()
        self.addCleanup(loop.close)
        ln = link.Link("box")
        turn = link.Turn("s-slow")
        ln.turns["a"] = turn
        events = []
        cancel_started = threading.Event()
        release_cancel = threading.Event()
        turn_done = threading.Event()

        def slow_fire(method, path, body=None):
            cancel_started.set()
            release_cancel.wait(10)
            events.append("slow_cancel_done")

        def record_out(msg):
            if msg.get("type") == "turn_end":
                events.append("turn_end")
                turn_done.set()

        loop_thread = threading.Thread(target=loop.run_forever, daemon=True)
        loop_thread.start()
        self.addCleanup(lambda: (loop.call_soon_threadsafe(loop.stop), loop_thread.join(5)))

        with mock.patch.object(link, "_fire_ask", side_effect=slow_fire), \
             mock.patch.object(ln, "out", side_effect=record_out):
            loop.call_soon_threadsafe(ln._cancel_turn, turn, loop)
            self.assertTrue(cancel_started.wait(5))
            loop.call_soon_threadsafe(ln._finish_turn, turn, lambda: (ln.turns.pop("a", None), ln.out({"type": "turn_end"})))
            # Wait > 0.2s (and confirm no timeout attribute exists on Turn) before releasing slow cancel
            self.assertFalse(hasattr(turn, "wait_cancels"))
            self.assertFalse(turn_done.wait(0.2))
            release_cancel.set()
            self.assertTrue(turn_done.wait(5))

        self.assertEqual(events, ["slow_cancel_done", "turn_end"])


if __name__ == "__main__":
    unittest.main()
