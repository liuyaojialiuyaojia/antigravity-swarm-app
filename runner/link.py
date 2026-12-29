#!/usr/bin/env python3
"""The runner's link to swarmd, the hub of Agentix.

runner.py starts it as a thread when this machine has a key (~/.config/agentix/runner.key) and a name
(~/.config/agentix/machine, written by install.sh). It dials out (<hub>/exec/<machine>) and does
what swarmd says, through the runner's own /v1 API on localhost:

- `send` gives an agent's conversation its next input (creating the conversation on the first turn) and
  reports what the transcript gains as steps, until the conversation rests; `cancel` stops it.
- `http` is one of the app's /v1 requests, answered as it streams.

Every ten minutes it copies what changed in this machine's conversations to swarmd (uplink.py).
Python standard library only.
"""

import asyncio
import base64
import contextlib
import http.client
import json
import os
import queue
import re
import ssl
import struct
import subprocess
import sys
import threading
import time
import traceback
import zlib
from urllib.parse import quote, urlsplit

import shared
import services
import state

HOME = os.path.expanduser("~")
SWARMD = os.environ.get("AGENTIX_SWARMD") or shared.SWARMD.replace("https://", "wss://", 1).replace("http://", "ws://", 1)
UPLINK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "uplink.py")
BOOTSTRAP = "/opt/agentix/bootstrap.py"
# One instance of an environment (a container) says which: the everyday one is the default machine new conversations
# start on; the one swarmd starts in Cloudflare when that is gone is on demand and hands off when it comes back.
INSTANCE = os.environ.get("AGENTIX_INSTANCE", "")  # "default", "on_demand" or empty for an ordinary machine
LOCAL = ("127.0.0.1", int(os.environ.get("RUNNER_PORT") or 41120))  # the runner's own /v1 API
# What an engine offers until its first conversation on this machine reports the real list.
FALLBACK = {
    "antigravity": {"models": ["gemini-4-neon-high", "gemini-4-neon-low"], "default": "gemini-4-neon-high", "family": "antigravity"},
    "claude-code": {"models": ["default", "opus", "sonnet", "haiku"], "default": "default", "family": "claude-code"},
    "codex": {"models": ["gpt-6.3-astra@high", "gpt-6.2-sol@high", "gpt-6.1-terra@high", "gpt-6-luna@high"], "default": "gpt-6.3-astra@high", "family": "codex"},
}
STEP_LIMIT = 200_000  # characters of one step sent to swarmd
BATCH = 0.5  # seconds of an event stream sent to swarmd as one message
# An event stream's keepalives and its opening padding: events of comment (": ...") and retry lines only. Data lines
# are JSON on one line, so a blank line never appears inside one.
KEEPALIVE = re.compile(rb"(?m)^(?:(?::|retry:)[^\n]*\n)+\n")


# Set when the runner starts shutting down (SIGUSR1 in-place restart or SIGTERM stop): the link stops speaking to
# swarmd and stops following conversations immediately so in-flight turns are handed off to the next runner cleanly.
HALTED = threading.Event()
_ACTIVE = None


class _Halted(Exception):
    """Raised inside local polling/RPC loops once the runner starts shutting down."""


def halt():
    """Immediately silence the swarmd link and close its WebSocket before runner exit."""
    HALTED.set()
    active = _ACTIVE
    if active is not None:
        active.halt()


def log(*parts):
    print(time.strftime("%H:%M:%S"), *parts, flush=True)


# The connection: a small WebSocket client -------------------------------------------------------


def proxy_for(host):
    """The HTTP proxy to reach host through, from https_proxy/no_proxy like curl, or None. Machines that only
    get out through a proxy (CodeLab) set them; elsewhere they are unset and the link dials directly."""
    url = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY")
    if not url:
        return None
    for entry in (os.environ.get("no_proxy") or os.environ.get("NO_PROXY") or "").split(","):
        entry = entry.strip().lstrip(".")
        if entry and (host == entry or host.endswith("." + entry)):
            return None
    p = urlsplit(url if "://" in url else "http://" + url)
    return p.hostname, p.port or 8080


def tunnel(proxy, host, port):
    """A socket to host:port through an HTTP proxy's CONNECT (blocking; run off the event loop)."""
    import socket
    sock = socket.create_connection(proxy, timeout=20)
    sock.sendall(("CONNECT %s:%d HTTP/1.1\r\nHost: %s:%d\r\n\r\n" % (host, port, host, port)).encode())
    head = b""
    while b"\r\n\r\n" not in head:
        chunk = sock.recv(4096)
        if not chunk:
            break
        head += chunk
    status = head.split(b"\r\n", 1)[0]
    if b" 200 " not in status + b" ":
        sock.close()
        raise ConnectionError("proxy refused: %s" % status.decode(errors="replace"))
    sock.settimeout(None)
    return sock


class Socket:
    def __init__(self, reader, writer):
        self.reader, self.writer = reader, writer

    @classmethod
    async def connect(cls, url, key):
        u = urlsplit(url)
        secure = u.scheme == "wss"
        port = u.port or (443 if secure else 80)
        tls = ssl.create_default_context() if secure else None
        proxy = proxy_for(u.hostname)
        if proxy:
            sock = await asyncio.wait_for(asyncio.get_running_loop().run_in_executor(None, tunnel, proxy, u.hostname, port), 20)
            opened = asyncio.open_connection(sock=sock, ssl=tls, server_hostname=u.hostname if tls else None, limit=1 << 26)
        else:
            opened = asyncio.open_connection(u.hostname, port, ssl=tls, limit=1 << 26)
        reader, writer = await asyncio.wait_for(opened, 20)
        nonce = base64.b64encode(os.urandom(16)).decode()
        writer.write(("GET %s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
                      "Sec-WebSocket-Version: 13\r\nAuthorization: Bearer %s\r\nUser-Agent: agentix-runner\r\n\r\n"
                      % (u.path, u.netloc, nonce, key)).encode())
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 20)
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            writer.close()
            raise ConnectionError("swarmd refused: %s" % head.split(b"\r\n", 1)[0].decode(errors="replace"))
        return cls(reader, writer)

    def _frame(self, opcode, payload):
        n = len(payload)
        head = bytes([0x80 | opcode]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n)
                                         if n < 65536 else bytes([0x80 | 127]) + struct.pack(">Q", n))
        mask = os.urandom(4)
        body = (int.from_bytes(payload, "big") ^ int.from_bytes((mask * (n // 4 + 1))[:n], "big")).to_bytes(n, "big") if n else b""
        self.writer.write(head + mask + body)

    async def send(self, text):
        self._frame(1, text.encode())
        await self.writer.drain()

    async def receive(self):
        """The next text message."""
        parts = []
        while True:
            b0, b1 = await self.reader.readexactly(2)
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", await self.reader.readexactly(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", await self.reader.readexactly(8))[0]
            payload = await self.reader.readexactly(n)
            opcode = b0 & 0x0F
            if opcode == 8:
                raise ConnectionError("swarmd closed the connection")
            if opcode == 9:
                self._frame(10, payload)
            elif opcode in (0, 1, 2):
                parts.append(payload)
                if b0 & 0x80:
                    return b"".join(parts).decode()

    def close(self):
        with contextlib.suppress(Exception):
            self.writer.close()


class Unreached(OSError):
    """The runner's API did not take the connection: nothing was sent."""


REACH = 30  # seconds to keep trying to connect, which also covers a runner restart (about 12 s)


class Busy(RuntimeError):
    """The runner refused for now (the conversation is still at work, e.g. a background task keeps its turn open): nothing
    was carried out and the same call can be made again later."""


def ask(method, path, body=None):
    """One call to the runner's own API.

    A connection that is not taken (reset, refused, or on macOS EINVAL from setsockopt on a socket already reset)
    is tried again for REACH seconds: nothing was sent, so any request can be. A GET is also tried again when the
    connection drops after it was sent; a POST then raises, since it may have been carried out."""
    deadline = time.monotonic() + REACH
    while True:
        if HALTED.is_set():
            raise _Halted()
        conn = http.client.HTTPConnection(*LOCAL, timeout=300)
        try:
            conn.connect()
        except OSError as e:
            conn.close()
            if HALTED.is_set():
                raise _Halted()
            if time.monotonic() > deadline:
                raise Unreached(*e.args) from e
            if HALTED.wait(0.5):
                raise _Halted()
            continue
        try:
            conn.request(method, path, body=json.dumps(body) if body is not None else None, headers={"Content-Type": "application/json"})
            response = conn.getresponse()
            data = json.loads(response.read() or b"{}")
            break
        except (ConnectionError, http.client.RemoteDisconnected):
            if HALTED.is_set():
                raise _Halted()
            if method != "GET" or time.monotonic() > deadline:
                raise
            if HALTED.wait(0.5):
                raise _Halted()
        finally:
            conn.close()
    if response.status == 503:
        raise Busy(data.get("error") or "busy")
    if response.status >= 400:
        raise RuntimeError(data.get("error") or "HTTP %d" % response.status)
    return data


def _fire_ask(method, path, body):
    """Fire-and-forget local runner call; ignores 404 (e.g. retired sessions no longer on disk)."""
    try:
        ask(method, path, body)
    except RuntimeError as e:
        if "not found" not in str(e).lower():
            log("ask failed", method, path, e)
    except Exception as e:
        log("ask failed", method, path, e)


def _bootstrap_script():
    """In containers, prefer the live repo copy of bootstrap.py when present so updates apply without image rebuilds."""
    if BOOTSTRAP == "/opt/agentix/bootstrap.py":
        repo_script = os.path.join(HOME, "projects", "infra", "apps", "swarm", "runtime", "bootstrap.py")
        if os.path.isfile(repo_script):
            return repo_script
    return BOOTSTRAP


def step_text(item):
    """A transcript item as the text of a step."""
    # A pending block may become the final reply with the same id and text.
    # Do not mark that reply as already reported while it is still folded.
    if item["kind"] == "commentary":
        return ""
    if item["kind"] != "tool":
        return item.get("text") or ""
    tool = item.get("tool") or {}
    return "\n".join(str(tool[k]) for k in ("name", "summary", "detail") if tool.get(k))


class Turn:
    def __init__(self, session_id):
        self.session_id = session_id
        self.cancelled = False
        self.pending_cancels = 0
        self.finish_cb = None
        self.finished = False


class Link:
    def __init__(self, machine):
        self.machine = machine
        self.socket = None
        self.mcp_failed = None  # latest local snapshot, never replay stale transitions
        self.backlog = []  # messages for swarmd written while it was unreachable
        self.turns = {}  # agent -> Turn
        self.handing_off = False
        self.own = {}  # conversation -> Turn, for the turns the user started from the app
        self.requests = {}  # tunnelled request id -> {head, chunks: [bytes], left}
        self.aborted = set()
        self.carrying = set()  # tunnelled requests being answered
        self._reconcile_lock = threading.Lock()
        self._reconcile_running = False
        self._reconcile_pending = False
        self._reconcile_version = None
        self.halted = threading.Event()
        self.loop = None
        self._tasks = []

    def _halted(self):
        return self.halted.is_set() or HALTED.is_set()

    def halt(self):
        """Stop talking to swarmd and drop the WebSocket immediately so nothing goes out while the runner exits."""
        self.halted.set()
        loop = self.loop
        if loop is not None and not loop.is_closed():
            done = threading.Event()

            def _stop():
                try:
                    self.backlog.clear()
                    self.aborted |= self.carrying
                    sock, self.socket = self.socket, None
                    if sock is not None:
                        sock.close()
                    for task in list(self._tasks):
                        task.cancel()
                    if hasattr(self, "wake"):
                        self.wake.set()
                finally:
                    done.set()

            try:
                on_loop = asyncio.get_running_loop() is loop
            except RuntimeError:
                on_loop = False
            if on_loop:
                _stop()
            else:
                try:
                    loop.call_soon_threadsafe(_stop)
                    done.wait(0.5)
                except RuntimeError:
                    pass
        else:
            self.backlog.clear()
            sock, self.socket = self.socket, None
            if sock is not None:
                sock.close()

    def out(self, message):
        if self._halted():
            return
        self.backlog.append(json.dumps(message, ensure_ascii=False))
        self.wake.set()

    def engines(self):
        """The engines this machine has and their models: the runner's lists, or FALLBACK until it has them."""
        meta = ask("GET", "/v1/meta")
        found = {}

        def _extra(eng):
            ex = {}
            for k in ("family", "account_id", "email", "name"):
                if eng.get(k):
                    ex["label" if k == "name" else k] = eng[k]
            return ex

        unified = meta.get("engines")
        has_agy = os.path.exists(os.path.join(HOME, ".local", "bin", "agy"))
        has_claude = os.path.exists(os.path.join(HOME, ".local", "bin", "claude"))
        has_codex = (
            os.path.exists(os.path.join(HOME, ".local", "share", "agentix", "codex-acp", "node_modules", ".bin", "codex-acp"))
            or os.path.exists(os.path.join(HOME, ".local", "bin", "codex"))
        )
        if isinstance(unified, list) and unified:
            for eng in unified:
                eid = eng.get("id")
                if not eid:
                    continue
                fam = (eng.get("family") or "").strip().lower()
                if not fam:
                    fam = "claude-code" if eid.startswith("claude") else ("codex" if eid.startswith("codex") else "antigravity")
                e_listed = [m["id"] for m in eng.get("models") or []]
                if e_listed:
                    found[eid] = {"models": e_listed, "default": eng.get("model") or e_listed[0], **_extra(eng)}
                elif fam == "antigravity" and has_agy:
                    found[eid] = {**FALLBACK["antigravity"], **_extra(eng)}
                elif fam == "claude-code" and has_claude:
                    found[eid] = {**FALLBACK["claude-code"], **_extra(eng)}
                elif fam == "codex" and has_codex:
                    found[eid] = {**FALLBACK["codex"], **_extra(eng)}
            return found

        listed = [m["id"] for m in meta.get("models") or []]
        agy_engines = meta.get("agyEngines")
        if isinstance(agy_engines, list) and agy_engines:
            for eng in agy_engines:
                eid = eng.get("id")
                if not eid:
                    continue
                a_listed = [m["id"] for m in eng.get("models") or []]
                if a_listed:
                    found[eid] = {"models": a_listed, "default": eng.get("model") or a_listed[0], **_extra(eng)}
                elif has_agy:
                    found[eid] = {**FALLBACK["antigravity"], **_extra(eng)}
        elif listed:
            found["antigravity"] = {"models": listed, "default": meta.get("model") or listed[0], "family": "antigravity"}
        elif has_agy:
            found["antigravity"] = FALLBACK["antigravity"]
        claude_engines = meta.get("claudeEngines")
        if isinstance(claude_engines, list) and claude_engines:
            for eng in claude_engines:
                eid = eng.get("id")
                if not eid:
                    continue
                c_listed = [m["id"] for m in eng.get("models") or []]
                if c_listed:
                    found[eid] = {"models": c_listed, "default": eng.get("model") or c_listed[0], **_extra(eng)}
                elif has_claude:
                    found[eid] = {**FALLBACK["claude-code"], **_extra(eng)}
        else:
            c_listed = [m["id"] for m in meta.get("claudeModels") or []]
            if c_listed:
                found["claude-code"] = {"models": c_listed, "default": meta.get("claudeModel") or c_listed[0]}
            elif has_claude:
                found["claude-code"] = FALLBACK["claude-code"]
        return found

    def _adopt_working(self, loop):
        """Adopt turns already working in surviving engine hosts (e.g. after a runner-only restart)
        before sending `hello`, so swarmd does not treat live turns as interrupted."""
        try:
            board = ask("GET", "/v1/board")
        except Exception:
            return []
        if "mcp_failed" in board:
            self.mcp_failed = board["mcp_failed"]
        ours = {turn.session_id for turn in list(self.turns.values())}
        for sid in board.get("working") or []:
            if sid not in ours and sid not in self.own:
                self.own[sid] = Turn(sid)
                threading.Thread(target=self.own_turn, args=(sid, loop), daemon=True).start()
        return []

    def hello(self, loop=None):
        self.offered = self.engines()
        if loop is not None:
            self._adopt_working(loop)
        # A Linux machine is a server that stays on; a Mac is a laptop that sleeps, restarts and moves between networks.
        # swarmd makes a server the main machine when one is connected.
        return {"type": "hello", "home": "~", "engines": self.offered,
                **({"mcp_failed": self.mcp_failed} if self.mcp_failed is not None else {}), "busy": sorted(self.turns), "own": sorted(self.own),
                "always_on": sys.platform.startswith("linux"), "default": INSTANCE == "default",
                "on_demand": INSTANCE == "on_demand"}

    async def mirror(self):
        """Every ten minutes, copy what changed in this machine's conversations to swarmd."""
        while True:
            await asyncio.sleep(600)
            if self.socket:
                python = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable
                proc = await asyncio.create_subprocess_exec("nice", "-n", "15", python, UPLINK, self.machine,
                                                            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
                out, _ = await proc.communicate()
                log("uplink:", (out.decode(errors="replace").strip().splitlines() or ["no output"])[-1])

    async def run(self):
        self.loop = asyncio.get_running_loop()
        self.wake = asyncio.Event()
        with open(os.path.join(HOME, ".config", "agentix", "runner.key")) as f:
            key = f.read().strip()
        # Same-machine SIGUSR1 restarts keep local disk and agyhosts intact: skip blocking R2 restore.
        # Cold starts / container rebuilds / fallback takeovers still restore from R2 before connecting.
        in_place, pending_saves = await asyncio.to_thread(state.consume_in_place_restart)
        if in_place:
            state.skip_restore_in_place(pending_saves)
        else:
            await asyncio.to_thread(state.restore)
        services.start()
        asyncio.create_task(self.mirror())
        threading.Thread(target=self.watch, args=(asyncio.get_running_loop(),), daemon=True).start()
        need_catch_up = False
        while not self._halted():
            try:
                # Build `hello` BEFORE opening the WebSocket so the moment WS upgrades (101) we send
                # `hello` and enter `_receive()` immediately with zero half-open dead zone.
                hello_msg = await asyncio.to_thread(self.hello, self.loop)
                if self._halted():
                    break
                url = "%s/exec/%s%s" % (SWARMD, self.machine, "?on_demand=1" if INSTANCE == "on_demand" else "")
                self.socket = await Socket.connect(url, key)
                if self._halted():
                    break
                await self.socket.send(json.dumps(hello_msg))
                tasks = [asyncio.create_task(self._receive()), asyncio.create_task(self._send())]
                self._tasks = tasks
                log("connected to", SWARMD)
                services.connected()
                if need_catch_up:
                    # Only catch up from R2 asynchronously after a 409 fallback handoff or reconnect,
                    # never synchronously on a half-open socket before hello/_receive.
                    need_catch_up = False
                    threading.Thread(target=state.catch_up, daemon=True).start()
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                self._tasks = []
                for task in tasks:
                    task.cancel()
                if self._halted():
                    break
                log("connection to swarmd lost:", repr(next(iter(done)).exception()))
                services.disconnected()
                need_catch_up = True
            except Exception as e:
                if self._halted():
                    break
                # If swarmd refused with 409 (another/on-demand instance handing off and flushing R2),
                # catch up asynchronously once we take over.
                if "409" in str(e):
                    need_catch_up = True
                # repr: a timeout's str() is empty, which hid why the link was down (2026-12-01).
                log("swarmd unreachable:", repr(e))
                services.disconnected()
            finally:
                self._tasks = []
            if self.socket:
                self.socket.close()
            self.socket = None
            # swarmd has given up on every request this connection carried.
            self.aborted |= self.carrying
            self.backlog = [text for text in self.backlog if not text.startswith('{"type": "http_')]
            if self._halted():
                break
            await asyncio.sleep(3)
        if self.socket:
            self.socket.close()
            self.socket = None

    async def _send(self):
        socket = self.socket
        pinged = time.monotonic()
        reported, refreshed = None, 0.0
        while not self._halted():
            # The first snapshot can precede registration of a newly created session.
            if self.mcp_failed is not None and (self.mcp_failed != reported or
                                                (self.mcp_failed and time.monotonic() - refreshed >= 60)):
                reported, refreshed = self.mcp_failed, time.monotonic()
                await socket.send(json.dumps({"type": "mcp_health", "mcp_failed": reported}))
            while self.backlog:
                if self._halted():
                    return
                await socket.send(self.backlog[0])
                self.backlog.pop(0)
            if self._halted():
                return
            # swarmd answers every ping, which is what tells _receive the connection is alive; so one goes out
            # every 20 seconds however busy the stream to swarmd is.
            if time.monotonic() - pinged >= 20:
                await socket.send("ping")
                engines = await asyncio.to_thread(self.engines)
                if self._halted():
                    return
                if engines != self.offered:
                    self.offered = engines
                    await socket.send(json.dumps({"type": "engines", "engines": engines}))
                pinged = time.monotonic()
            self.wake.clear()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.wake.wait(), 20 - (time.monotonic() - pinged))

    async def _receive(self):
        while not self._halted():
            text = await asyncio.wait_for(self.socket.receive(), 60)  # a pong at least every 20 seconds
            if self._halted():
                return
            if text == "pong":
                continue
            m = json.loads(text)
            if m["type"] == "http":
                self.requests[m["id"]] = {"head": m, "chunks": [], "left": m.get("chunks") or 0}
            elif m["type"] == "http_data" and m["id"] in self.requests:
                self.requests[m["id"]]["chunks"].append(base64.b64decode(m["data"]))
                self.requests[m["id"]]["left"] -= 1
            elif m["type"] == "http_abort":
                self.aborted.add(m["id"])
            elif m["type"] == "shared":
                shared.NUDGE.set()
            elif m["type"] == "config" and m.get("name") == "environment":
                self.reconcile_environment(m.get("version"))
            elif m["type"] == "names":
                threading.Thread(target=self.show, args=(m, "/v1/board/names"), daemon=True).start()
            elif m["type"] == "progress":
                threading.Thread(target=self.show, args=(m, "/v1/progress"), daemon=True).start()
            elif m["type"] == "organize":
                # Only visual/title fields live on runner; pin state lives authoritatively in swarmd.
                body = {k: m[k] for k in ("title", "shape", "face", "color") if k in m}
                if body:
                    threading.Thread(target=_fire_ask, args=("POST", "/v1/sessions/%s/organize" % m["session"], body), daemon=True).start()
            elif m["type"] == "error" and m.get("session") and m.get("text"):
                threading.Thread(target=_fire_ask, args=("POST", "/v1/sessions/%s/error" % quote(m["session"]), {"text": m["text"]}), daemon=True).start()
            elif m["type"] == "set_engine" and m.get("session_id"):
                body = {"engine": m.get("engine"), "model": m.get("model"), "lazy": True}
                threading.Thread(target=self.set_engine, args=(m["session_id"], body), daemon=True).start()
            elif m["type"] == "handoff" and not self.handing_off:
                self.handing_off = True
                threading.Thread(target=self.hand_off, args=(asyncio.get_running_loop(),), daemon=True).start()
            elif m["type"] == "whose":
                threading.Thread(target=self.whose, args=(m, asyncio.get_running_loop()), daemon=True).start()
            elif m["type"] == "send":
                self.turns[m["agent"]] = turn = Turn(m.get("session_id"))
                threading.Thread(target=self.turn, args=(m, turn, asyncio.get_running_loop()), daemon=True).start()
            elif m["type"] == "cancel" and (m["agent"] in self.turns or m.get("session_id") in self.own):
                turn = self.turns.get(m["agent"]) or self.own[m["session_id"]]
                self._cancel_turn(turn, asyncio.get_running_loop())
            request = self.requests.get(m.get("id")) if m["type"] in ("http", "http_data") else None
            if request and request["left"] <= 0:
                del self.requests[m["id"]]
                threading.Thread(target=self.carry, args=(request["head"], b"".join(request["chunks"]), asyncio.get_running_loop()),
                                 daemon=True).start()

    def carry(self, m, body, loop):
        """One of the app's requests, made to the runner; the answer goes back as it arrives (events are a stream)."""
        if self._halted():
            return
        out = lambda message: (not self._halted()) and loop.call_soon_threadsafe(self.out, dict(message, id=m["id"]))  # noqa: E731
        self.carrying.add(m["id"])
        try:
            conn = http.client.HTTPConnection(*LOCAL, timeout=900)
            headers = {"Content-Type": m.get("content_type") or "application/json"} if body else {}
            if m.get("range"):
                headers["Range"] = str(m["range"])
            conn.request(m["method"], m["path"], body=body or None, headers=headers)
            response = conn.getresponse()
            if self._halted():
                conn.close()
                return
            keep = ("content-type", "cache-control", "content-disposition", "etag", "last-modified",
                    "accept-ranges", "content-range", "content-length", "location")
            # A swarmd that can inflate says so (`z`): the answer then goes deflated, a third of the bytes for JSON and a
            # seventh for an event stream, all of it uploaded from the runner's machine (2026-12-03).
            deflate = zlib.compressobj(6, zlib.DEFLATED, -15) if m.get("z") else None

            def send(data):
                if data and not self._halted():
                    out(dict({"type": "http_body", "data": base64.b64encode(data).decode()}, **({"z": 1} if deflate else {})))
            out(dict({"type": "http_head", "status": response.status, "headers": {k: v for k, v in response.getheaders() if k.lower() in keep}},
                     **({"z": 1} if deflate else {})))
            if (response.getheader("content-type") or "").startswith("text/event-stream"):
                # Each batch flushed whole, so the app gets its events as they come.
                self.pour(m["id"], response, lambda data: send(deflate.compress(data) + deflate.flush(zlib.Z_SYNC_FLUSH) if deflate else data))
            while m["id"] not in self.aborted and not self._halted():
                chunk = response.read1(256 * 1024)
                if not chunk:
                    break
                if m["id"] in self.aborted or self._halted():
                    break
                send(deflate.compress(chunk) if deflate else chunk)
            if deflate and m["id"] not in self.aborted and not self._halted():
                send(deflate.flush())
            conn.close()
            # A request swarmd gave up on (the connection it came on is gone) gets nothing more: its number may by
            # now be another request's.
            if m["id"] not in self.aborted and not self._halted():
                out({"type": "http_end"})
        except Exception as e:
            if m["id"] not in self.aborted and not self._halted():
                out({"type": "http_end", "error": "runner: %s" % (e or type(e).__name__)})
        self.carrying.discard(m["id"])
        self.aborted.discard(m["id"])

    def pour(self, rid, response, send):
        """An event stream, sent on in batches: every message wakes swarmd's Hub object, which bills by the time it is
        awake, so what arrives within BATCH seconds goes as one message, and the stream's keepalives not at all (the
        Worker that holds the app's stream sends its own). Returns when the stream ends or is aborted."""
        chunks, stop = queue.Queue(), threading.Event()

        def read():
            # Ends with the stream, or on the first read after an abort (the runner's keepalives come every 15 s).
            try:
                while not stop.is_set():
                    chunk = response.read1(256 * 1024)
                    chunks.put(chunk)
                    if not chunk:
                        return
                response.close()
            except Exception:
                chunks.put(b"")
        threading.Thread(target=read, daemon=True).start()
        ended = False
        while not ended:
            if rid in self.aborted or self._halted():
                stop.set()
                return
            try:
                batch = [chunks.get(timeout=5)]
            except queue.Empty:
                continue
            deadline = time.monotonic() + BATCH
            while batch[-1] and time.monotonic() < deadline:
                try:
                    batch.append(chunks.get(timeout=deadline - time.monotonic()))
                except queue.Empty:
                    break
            ended = not batch[-1]
            data = KEEPALIVE.sub(b"", b"".join(batch))
            if data:
                send(data)

    def whose(self, m, loop):
        """swarmd asks whose call reached the agentix plugin; a conversation here answers with what the board needs."""
        if self._halted():
            return
        answer = {}
        try:
            q = "&".join("%s=%s" % (k, quote(str(m[k]))) for k in ("conversation_id", "tool_use_id", "nonce") if m.get(k))
            answer = ask("GET", "/v1/board/whose?" + q)
            # A conversation this link is making for an agent, before swarmd has heard its id.
            sid = answer.get("session_id")
            answer["agent"] = answer.get("agent") or next((name for name, t in self.turns.items() if sid and t.session_id == sid), None)
            # A transcript the runner has not scanned yet counts only when it is one this link is running for an agent.
            if not answer.get("cwd") and not answer["agent"]:
                answer = {}
        except _Halted:
            return
        except Exception as e:
            if self._halted():
                return
            log("whose failed", e)
        if self._halted():
            return
        loop.call_soon_threadsafe(self.out, {"type": "whose_answer", "id": m["id"], **{k: v for k, v in answer.items() if v}})

    def show(self, m, path="/v1/board/names"):
        error = None
        for attempt in range(6):  # the runner may still be starting
            if self._halted():
                return
            try:
                return ask("POST", path, m)
            except _Halted:
                return
            except Busy as e:
                error = e
            except RuntimeError as e:
                log("board update was not taken:", path, m.get("session"), e)
                return
            except Exception as e:
                error = e
            if self.halted.wait(5):
                return
        log("board update was not taken:", path, m.get("session"), error)

    def set_engine(self, sid, body):
        try:
            ask("POST", "/v1/sessions/%s/model" % sid, body)
        except Exception as e:
            log("set_engine failed", sid, e)

    def follow(self, sid, seen, out, users=False, skip_user=None):
        """Report what a conversation's transcript gains until it rests: how it ended. With `users`, the user's messages
        too: in a turn he started from the app (or steered mid-turn) they reach the transcript only here, not through
        swarmd. `skip_user`, when given, skips one matching initial user item already recorded by swarmd's pump()."""
        kinds = ("agent", "tool", "error") + (("user",) if users else ())
        errors = {}  # id -> text of the error items reported
        started, rested, said = time.monotonic(), 0, None
        while rested < 3:
            if self.halted.wait(1) or HALTED.is_set():
                raise _Halted()
            page = ask("GET", "/v1/sessions/%s?limit=40&follow=1" % sid)["session"]
            if self._halted():
                raise _Halted()
            for item in page["items"]:
                text = step_text(item)
                # An item can show under a second id while agy writes it down: the text just reported is not new.
                if item["id"] not in seen and (item["kind"], text) == said:
                    seen[item["id"]] = text
                if item["kind"] in kinds and text:
                    # Streaming text changes its id when written down, so wait until at rest. An error waits too: agy
                    # writes one for every failed model call and retries, and the runner drops it from the transcript
                    # once a retry answers (app-bugs#178), so only one still there at rest ended the turn.
                    if not rested and (item.get("live") or item["kind"] == "error"):
                        continue
                    if seen.get(item["id"]) != text:
                        if item["kind"] == "user" and skip_user is not None and text.strip() == skip_user:
                            skip_user = None
                            seen[item["id"]] = text
                            continue
                        tool = (item.get("tool") or {}).get("name") if item["kind"] == "tool" else None
                        role = "user" if item["kind"] == "user" else "tool" if tool else "assistant"
                        out({"type": "step", "role": role, "tool": tool, "text": text[:STEP_LIMIT],
                             "key": "h-%s:%s" % (sid, item["id"])})
                        said = (item["kind"], text)
                        if item["kind"] == "error":
                            errors[item["id"]] = text
                        seen[item["id"]] = text
                else:
                    seen[item["id"]] = text
            # A turn is over when the conversation has rested for three looks in a row (it takes a moment to start).
            # Text still streaming in changes its id when it is written down, so it is reported only once at rest.
            rested = rested + 1 if not page.get("working") and time.monotonic() - started > 5 else 0
        # The turn failed only on an error still in the transcript: one reported during a short rest between two
        # attempts is gone once the retry answered.
        left = [errors[item["id"]] for item in page["items"] if item["id"] in errors]
        return ("error", left[-1]) if left else ("end_turn", None)

    def watch(self, loop):
        """Turns the user starts from the app in a board agent's conversation: swarmd is told of them like its own, so
        the agent shows as working, its steps are kept, and board posts wait for the turn's end."""
        titles, models = {}, {}
        while not loop.is_closed() and not self._halted():
            if self.halted.wait(2) or HALTED.is_set():
                return
            try:
                board = ask("GET", "/v1/board")
            except _Halted:
                return
            except Exception:
                continue
            if self._halted():
                return
            if "mcp_failed" in board and board["mcp_failed"] != self.mcp_failed:
                self.mcp_failed = board["mcp_failed"]
                loop.call_soon_threadsafe(self.wake.set)
            working = board["working"]
            for sid, title in board.get("titles", {}).items():
                if titles.get(sid) != title:
                    titles[sid] = title
                    loop.call_soon_threadsafe(self.out, {"type": "title", "session_id": sid, "title": title})
            # A model the conversation moved to by itself (Claude Code's retry of a refused turn on its fallback model,
            # a switch in the app): swarmd takes it, or the next board post would switch the conversation back. The
            # first look is only remembered, since swarmd may have just been given a model this turn has not applied.
            for sid, model in board.get("models", {}).items():
                if sid in models and models[sid] != model:
                    loop.call_soon_threadsafe(self.out, {"type": "model", "session_id": sid, "model": model})
                models[sid] = model
            ours = {turn.session_id for turn in list(self.turns.values())}
            for sid in working:
                if sid not in ours and sid not in self.own:
                    self.own[sid] = Turn(sid)
                    threading.Thread(target=self.own_turn, args=(sid, loop), daemon=True).start()

    def hand_off(self, loop):
        """The usual instance is back: finish the turns at hand (swarmd queues new ones meanwhile), write everything to
        R2, say so and leave. swarmd lets the usual instance in after 15 minutes anyway."""
        log("handing off: waiting for", len(self.turns) + len(self.own), "turns")
        deadline = time.monotonic() + 14 * 60
        while (self.turns or self.own) and time.monotonic() < deadline:
            time.sleep(2)
        services.halt(shutdown=True)
        state.flush(deadline - time.monotonic() + 30)
        loop.call_soon_threadsafe(self.out, {"type": "handed_off"})
        time.sleep(5)
        log("handed off: exiting")
        os._exit(0)

    def reconcile_environment(self, version=None):
        """Coalesced async `bootstrap.py --refresh` when swarmd pushes an `environment` config change.
        Only runs in containers where BOOTSTRAP exists; concurrent pushes collapse into one follow-up pass."""
        if not os.path.exists(BOOTSTRAP):
            return
        with self._reconcile_lock:
            self._reconcile_version = version
            if self._reconcile_running:
                self._reconcile_pending = True
                return
            self._reconcile_running = True
            self._reconcile_pending = False
        threading.Thread(target=self._reconcile_loop, daemon=True).start()

    def _reconcile_loop(self):
        try:
            while True:
                with self._reconcile_lock:
                    version = self._reconcile_version
                python = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable
                script = _bootstrap_script()
                try:
                    r = subprocess.run([python, script, "--refresh"], capture_output=True, text=True, timeout=900)
                    last = ((r.stdout or r.stderr).strip().splitlines() or ["ok"])[-1]
                    if r.returncode:
                        log("environment reconcile v%s failed (%d):" % (version, r.returncode), last)
                    else:
                        log("environment reconcile v%s:" % version, last)
                except Exception as e:
                    log("environment reconcile v%s failed:" % version, repr(e))
                with self._reconcile_lock:
                    if self._reconcile_pending:
                        self._reconcile_pending = False
                        continue
                    self._reconcile_running = False
                    return
        except BaseException:
            with self._reconcile_lock:
                self._reconcile_running = False
            raise

    def own_turn(self, sid, loop):
        if self._halted():
            return
        turn = self.own.get(sid)
        out = lambda message: (not self._halted()) and loop.call_soon_threadsafe(self.out, dict(message, session_id=sid))  # noqa: E731
        stop, error = "end_turn", None
        try:
            out({"type": "own_turn"})
            items = ask("GET", "/v1/sessions/%s?limit=40&follow=1" % sid)["session"]["items"]
            # The turn began with his last message, unless the agent has answered since: then the runner already shows
            # the conversation as working while his message is not in the transcript yet, and it comes in follow.
            # Ignore in-flight streaming replies (`live`) from the current turn so they do not hide his prompt.
            said = max((i for i, item in enumerate(items) if item["kind"] == "user"), default=-1)
            replied = max((i for i, item in enumerate(items) if item["kind"] in ("agent", "error") and not item.get("live")), default=-1)
            start = said if said > replied else len(items)
            stop, error = self.follow(sid, {item["id"]: step_text(item) for item in items[:start]}, out, users=True)
            if turn and turn.cancelled:
                stop, error = "cancelled", None
        except _Halted:
            return
        except Exception:
            if self._halted():
                return
            log("own turn failed", sid, traceback.format_exc())
        if self._halted():
            return

        state.save(sid)

        def end():
            if self._halted():
                return
            if self.own.get(sid) is turn or turn is None:
                self.own.pop(sid, None)
            self.out({"type": "own_end", "session_id": sid, "stop": stop, "error": error})
        loop.call_soon_threadsafe(self._finish_turn, turn, end)

    def _cancel_turn(self, turn, loop):
        """Event-loop serialized cancel tracking so turn_end/own_end never fires before in-flight cancels finish."""
        turn.cancelled = True
        if turn.session_id and not turn.finished:
            turn.pending_cancels += 1
            sid = turn.session_id

            def _run_cancel():
                try:
                    _fire_ask("POST", "/v1/sessions/%s/cancel" % sid, {})
                finally:
                    if not self._halted():
                        with contextlib.suppress(RuntimeError):
                            loop.call_soon_threadsafe(self._cancel_done, turn)

            threading.Thread(target=_run_cancel, daemon=True).start()

    def _cancel_done(self, turn):
        if self._halted():
            return
        turn.pending_cancels = max(0, turn.pending_cancels - 1)
        if turn.pending_cancels == 0 and turn.finish_cb is not None and not turn.finished:
            cb = turn.finish_cb
            turn.finish_cb = None
            turn.finished = True
            cb()

    def _finish_turn(self, turn, cb):
        if self._halted():
            return
        if turn is None or turn.pending_cancels == 0:
            if turn is not None:
                turn.finished = True
            cb()
        else:
            turn.finish_cb = cb

    def turn(self, m, turn, loop):
        """One turn of an agent: hand its conversation the input, then report what the transcript gains until it rests."""
        if self._halted():
            return
        out = lambda message: (not self._halted()) and loop.call_soon_threadsafe(self.out, dict(message, agent=m["agent"]))  # noqa: E731
        stop, error, given = "end_turn", None, False  # given: the input reached the conversation, or may have
        undelivered = False  # nothing reached the conversation and trying again later can work
        handed = False  # the runner took the input: from here a failure must not resend it
        try:
            sid, seen = m.get("session_id"), {}
            if sid:
                page = ask("GET", "/v1/sessions/%s?limit=40&follow=1" % sid)["session"]
                seen = {i["id"]: step_text(i) for i in page["items"]}
                eng = m.get("engine") or ""
                # Both engines have accounts: the turn has to run on the one swarmd says the agent is on.
                is_claude = eng == "claude-code" or eng.startswith("claude-code-")
                is_codex = eng == "codex" or eng.startswith("codex-")
                is_agy = eng == "antigravity" or eng.startswith("antigravity-")
                default = "claude-code" if is_claude else ("codex" if is_codex else "antigravity")
                acct_changed = (is_claude or is_codex or is_agy) and (page.get("account") or default) != eng
                if turn.cancelled:
                    stop, error = "cancelled", None
                else:
                    if (m.get("model") and page.get("model") != m["model"]) or acct_changed:
                        body = {"model": m["model"]}
                        if is_claude or is_codex or is_agy:
                            body["engine"] = eng
                        ask("POST", "/v1/sessions/%s/model" % sid, body)
                    if turn.cancelled:
                        stop, error = "cancelled", None
                    else:
                        given = True
                        msg_payload = {"text": m["text"], "agent": m["agent"], "by": m.get("by")}
                        if "roles" in m:
                            msg_payload.update(roles=m["roles"], role_version=m.get("role_version", 0))
                        if "compact_at" in m:
                            msg_payload["compact_at"] = m["compact_at"]
                        if m.get("idle_hint"):
                            msg_payload["idle_hint"] = m["idle_hint"]
                        receipt = ask("POST", "/v1/sessions/%s/messages" % sid, msg_payload)
                        handed = True
                        if (receipt or {}).get("recycled_to"):
                            sid = turn.session_id = receipt["recycled_to"]
                            seen = {}
                        if turn.cancelled:
                            _fire_ask("POST", "/v1/sessions/%s/cancel" % sid, {})
                            stop, error = "cancelled", None
            else:
                if turn.cancelled:
                    stop, error = "cancelled", None
                else:
                    raw_path = str(m["cwd"] or "")
                    raw_cwd = (HOME if raw_path == "~" else os.path.join(HOME, raw_path[2:]) if raw_path.startswith("~/") else os.path.expanduser(raw_path))
                    # Never recreate removed legacy ~/Projects/... folders on cloud containers; converge onto ~/workspace.
                    # Worktree targets (~/worktrees/<agent>/<repo> or explicit `repo`) pass through without mkdir so
                    # runner's new_session creates the real git worktree.
                    legacy_projects = os.path.join(HOME, "Projects")
                    worktrees_prefix = os.path.join(HOME, "worktrees") + os.sep
                    is_worktree_target = bool(m.get("repo")) or raw_cwd.startswith(worktrees_prefix)
                    if is_worktree_target:
                        cwd = raw_cwd
                    elif INSTANCE and (raw_cwd == legacy_projects or raw_cwd.startswith(legacy_projects + os.sep) or not os.path.isdir(raw_cwd)):
                        cwd = os.path.join(HOME, "workspace")
                        os.makedirs(cwd, exist_ok=True)
                    else:
                        cwd = os.path.realpath(raw_cwd)
                        os.makedirs(cwd, exist_ok=True)
                    if turn.cancelled:
                        stop, error = "cancelled", None
                    else:
                        given = True
                        eng = m.get("engine") or ""
                        # Non-default engines (Claude Code, Codex) and secondary accounts must be named explicitly,
                        # or runner.new_session creates an Antigravity session on account 1 (app-bugs#378).
                        post_eng = "claude" if eng == "claude-code" else (
                            eng if (eng in ("claude", "codex") or eng.startswith(("claude-", "codex-", "antigravity-"))) else None)
                        payload = {"text": m["text"], "cwd": cwd, "model": m["model"], "agent": m["agent"],
                                   "engine": post_eng, "by": m.get("by")}
                        if "roles" in m:
                            payload.update(roles=m["roles"], role_version=m.get("role_version", 0))
                        for k in ("title", "repo", "compact_at"):
                            if m.get(k):
                                payload[k] = m[k]
                        made = ask("POST", "/v1/sessions", payload)
                        handed = True
                        sid = turn.session_id = made["session"]["id"]
                        if turn.cancelled:
                            _fire_ask("POST", "/v1/sessions/%s/cancel" % sid, {})
                            stop, error = "cancelled", None
                        else:
                            out({"type": "session", "turn": m["turn"], "session_id": sid})
            if not turn.cancelled:
                # Board/brief/runner prompts render as kind="inbox"; direct prompts (by=None) were already written as a user
                # step by swarmd's pump(). Keep `users=True` so mid-turn app steers from the user are still recorded as steps.
                skip_user = None if m.get("by") else (m.get("text") or "").strip()
                stop, error = self.follow(sid, seen, out, users=True, skip_user=skip_user)
                if turn.cancelled:
                    stop, error = "cancelled", None
        except _Halted:
            return
        except Exception as e:
            if self._halted():
                return
            if turn.cancelled:
                stop, error, undelivered = "cancelled", None, False
                given = False
            else:
                stop, error = "error", str(e) or type(e).__name__
                # Only a call that never connected, or one the runner refused for now, left nothing behind: swarmd gives the
                # input again after a backoff. Anything else (an unknown conversation, an unconfigured account) would fail the
                # same way every time, so the turn fails once and whoever started the agent hears of it.
                undelivered = isinstance(e, (Unreached, Busy)) and not handed
                given = given and not undelivered
                log("turn failed", m["agent"], traceback.format_exc())
        if self._halted():
            return
        log("turn", m["turn"], "of", m["agent"], stop, error or "", "" if given or stop != "error" else "(not given)")
        state.save(turn.session_id)

        def end():
            if self._halted():
                return
            if self.turns.get(m["agent"]) is turn:
                del self.turns[m["agent"]]
            self.out({"type": "turn_end", "agent": m["agent"], "turn": m["turn"], "stop": stop, "error": error,
                      "undelivered": stop == "error" and undelivered})
        loop.call_soon_threadsafe(self._finish_turn, turn, end)


def start():
    """Runs the link in its own thread, when this machine has a key and a name for swarmd."""
    global _ACTIVE
    try:
        with open(os.path.join(HOME, ".config", "agentix", "machine")) as f:
            machine = f.read().strip()
        if not os.path.exists(os.path.join(HOME, ".config", "agentix", "runner.key")):
            raise FileNotFoundError
    except OSError:
        return log("no key or machine name in ~/.config/agentix: not linked to swarmd")
    active = Link(machine)
    _ACTIVE = active
    threading.Thread(target=lambda: asyncio.run(active.run()), daemon=True).start()
