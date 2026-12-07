#!/usr/bin/env python3
"""The Agentix runner: runs agents on this machine (standalone direct mode or linked to swarmd)
and is the app's backend here.

It drives `agy acp` processes (Antigravity CLI over the Agent Client Protocol, one per folder,
each kept by agyhost.py so they outlive a runner restart), keeps every
conversation it has opened, follows the swarm boards Antigravity writes to disk, and serves
all of it on RUNNER_HOST:RUNNER_PORT (127.0.0.1:41120 by default):

    GET  /v1/health
    GET  /v1/meta                           models and folders for a new conversation
    GET  /v1/sessions                       conversations (workers left out), archived ones apart, sections
    POST /v1/sessions   {text, cwd?, model?, attachments?, engine?, agent?}   new conversation (agent: the board
                                            agent swarmd started it for, from the link)
    GET  /v1/board/whose?conversation_id=|tool_use_id=   which conversation here made a call to the agentix plugin
    GET  /v1/sessions/<id>                  one conversation: transcript, swarm members, board
                                            (?slim=1&limit=80&before=<id>&include_swarm=0|1)
    GET  /v1/swarms/<id>                    one swarm's members, board, plan, channels, frames, attention
    GET  /v1/swarms/<id>/frames/<frame_id>  verified progress reel frame image (?thumb=1)
    GET  /v1/sessions/<id>/items/<item>     one transcript item with its whole output
    GET  /v1/sessions/<id>/media/<step>/<idx>  image/media from a conversation step (?thumb=1)
    GET  /v1/sessions/<id>/brain/<path:rel> controlled read of a file under brain/<id>/ (?thumb=1)
    GET  /v1/sessions/<id>/artifacts        artifact index for a conversation
    GET  /v1/sessions/<id>/artifacts/<rel>  artifact metadata + text content
    POST /v1/sessions/<id>/artifacts/<rel>/feedback  {action: "proceed"|"comment", text?}
    GET  /v1/sessions/<id>/uploads/<file>   uploaded attachment for a pending message
    GET  /v1/sessions/<id>/turn?step=N       one turn's latency (pending, preparing, first token, working) and
                                             every model call in it (tokens, time to first token, prefill and
                                             decode speed), from agy's own records
    GET  /v1/sessions/<id>/info             times, counts, tokens, what fills the context window and where the time went
    POST /v1/board {session, title, model, members, posts}         an Agentix board group led by a conversation
    POST /v1/progress {session, progress}   a board agent's progress, shown in its conversation
                                            here, from the link: shown as that conversation's swarm
    POST /v1/sessions/<id>/messages {text, attachments?, invert?}   send (to a worker: only it receives it)
    POST /v1/sessions/<id>/read {device_id?} mark conversation read across devices and clear notifications
    POST /v1/sessions/<id>/notifications/dismiss {device_id?} dismiss notifications across devices without marking read
    GET  /v1/notifications/state            authoritative cleared/active-alert session IDs for foreground reconciliation
    POST /v1/sessions/<id>/cancel           stop the running turn
    POST /v1/sessions/<id>/model {model}    switch the model
    POST /v1/sessions/<id>/organize {pinned?, section?, archived?, title?, shape?, face?, color?}  (pinned: the time it was pinned, which orders the pinned rows; on a worker it shows it under its coordinator)
                                            title on a worker renames it in the app only (its swarm
                                            name, which the board and agents use, stays)
                                            shape/face/color: the hand-picked bloub avatar (a shape
                                            and a face name from the app's tables) and hex color;
                                            the app picks each itself when absent
    POST /v1/sections {sections} or {rename, to}   the user's own sections, in order
    POST /v1/requests/<id> {answers} or {decline} or {option}   answer a question the agent asked
                                            (answers: question key -> option id, ids, or text)
    POST /v1/presence {device_id, active_session, active}   short-lived active-viewer lease for push suppression
    GET  /v1/events?since=<seq>&v=3         server-sent events: items, state, list, swarm(_members|_board), reset
                                            (v=3: swarm_members_delta {members changed, names} for swarm_members)
    GET  /v1/usage                          remaining model quota per group (5-hour and weekly)
    GET  /v1/settings                       agy version and the settings.json keys the app can change
    POST /v1/settings {key: value, ...}     write those keys to agy's settings.json
    POST /v1/prefs {key: value}             the app's shared settings (also in GET /v1/sessions as prefs)
    GET  /v1/control, POST {key, value}     every setting the app offers, in one list (the board's settings tool)
    POST /v1/plugins/<name> {enabled}       enable or disable an agy plugin, returns {plugin: its overview row}
    GET  /v1/plugins/overview               every installed plugin: contents, last real-call check, 7-day calls
    GET  /v1/plugins/<name>?days=7          one plugin: its tools with call stats, the last day of checks
    GET  /v1/plugins/<name>/calls?tool=&limit=&failed=   recent tool calls with what they returned
    GET  /v1/plugins/<name>/icon            the plugin's icon.png
    POST /v1/plugins/<name>/check           run its check now
    GET  /v1/instructions[?target=...]      instructions (target=agentix|gemini|claude; default gemini + `items` map)
    GET  /v1/file?path=<abs or ~/...>       a text file on this Mac, for file:// links in answers
    GET  /v1/fs/<abs path>                  any file on this Mac as is, for static pages opened in the app
    POST /v1/instructions[?target=...]      write instructions ({text, target?}; empty text removes the file)
    GET  /v1/rules                          the rule files in ~/.gemini/config/rules (name, trigger, size)
    GET  /v1/rules/<name>                   one rule: its trigger and body (the text after the frontmatter)
    POST /v1/rules/<name> {body?, trigger?, create?}   create or update a rule (trigger "" removes it)
    DELETE /v1/rules/<name>                 move a rule file to ~/.local/share/agentix/deleted-rules
    POST /v1/telemetry {device, build, events}   the app's timings and failures
    GET  /v1/telemetry?kind=&src=&session=&since=&until=&limit=   stored events, newest first
    GET  /v1/telemetry/summary?hours=24     count, p50, p95 and max per source and kind

Transcripts are read from Antigravity's own conversation files, so conversations made in the
Antigravity app show too (read only: only the CLI's can be driven from here). Text streams in
over ACP while a turn runs and is replaced by the file's copy once the step is written.

Standard library only, Python 3.9+ (it runs on the system python3).
"""

import atexit
import base64
import binascii
import calendar
import collections
import datetime
import email.utils
import contextlib
import fcntl
import glob
import hashlib
import hmac
import json
import math
import mimetypes
import os
import queue
import resource
import re
import shlex
import unicodedata
import signal
import struct
import socket
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.request
import uuid
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse
from zoneinfo import ZoneInfo

import link
import shared
import live_summary
import pluginstats
import tools
import moving
import state as r2state
import agyaccount

_RUNTIME_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "runtime")
if _RUNTIME_DIR not in sys.path:
    sys.path.append(_RUNTIME_DIR)
try:
    import worktrees as _worktrees
except ImportError:
    _worktrees = None

PORT = int(os.environ.get("RUNNER_PORT") or 41120)
HOST = os.environ.get("RUNNER_HOST") or "127.0.0.1"
TOKEN = os.environ.get("RUNNER_TOKEN") or ""
TOKEN_COOKIE = "agentix_token"
HOME = os.path.expanduser("~")
DEFAULT_WORKSPACE = os.path.join(HOME, "workspace")
DIRS = {"cli": os.path.join(HOME, ".gemini", "antigravity-cli")}
STATE = os.path.join(HOME, ".local", "share", "agentix")
ARTIFACTS = os.path.join(HOME, "artifacts")
MODELS_CACHE = os.path.join(STATE, "models.json")
APP_PREFS_FILE = os.path.join(STATE, "app-prefs.json")
COMMANDS_CACHE = os.path.join(STATE, "commands.json")
ORGANIZE = os.path.join(STATE, "organize.json")
UPLOADS = os.path.join(STATE, "uploads")
AGY = [os.path.join(HOME, ".local", "bin", "agy"), "acp", "--dangerously-skip-permissions"]
AGY_LOG_DIR = os.path.join(DIRS["cli"], "log")
# Antigravity accounts (agyaccount.py): the plain login is engine `antigravity`, every extra one
# `antigravity-2`, ... Each gets its own agy processes, signed in with its own Google account, while
# the conversation databases, plugins, skills and rules stay shared, so a conversation can move
# between accounts in place the way the Claude Code accounts do.
AGY_DEFAULT = agyaccount.DEFAULT["id"]
AGY_SESSIONS = os.path.join(STATE, "agy.json")
# agy fetches the account's feature flags once when it starts. When that request fails (the network
# drops for a few seconds) the process runs for good without swarm, plan, compact and teamwork, and
# every conversation loaded into it loses those tools. Its log says so in the first seconds.
AGY_OFFLINE_RE = re.compile(r'Failed to poll ListExperiments: (?!.*not logged)|v1internal:loadCodeAssist": ')
AGY_OFFLINE_RETRIES = 3
ENV = dict(os.environ, PATH="/opt/homebrew/bin:%s/.local/bin:%s/.gemini/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin" % (HOME, HOME))
EVENT_KEEP = 4000
LIVE_FLUSH_INTERVAL = 0.2
INCLUDE_SWARM_BOARD_LIMIT = 40
BODY_READ_TIMEOUT = 30.0
# How long packing a conversation waits for a turn that is still winding down before it refuses (swarmd's carry).
EXPORT_WAIT = 45.0
UPLOADS_MAX_AGE = 7 * 86400
PUMP_FAST_INTERVAL = 0.125
PUMP_IDLE_INTERVAL = 0.5
PUMP_POLL_INTERVAL = 0.5
PUMP_SCAN_INTERVAL = 2.5
TURN_DEBOUNCE_FAST = 0.5
TURN_DEBOUNCE_SLOW = 2.0
MAX_NOTIFY_AGE = 300.0
PRESENCE_TTL = 60.0
NOTIFY_BODY_MAX = 240
MAX_BODY_BYTES = 25 * 1024 * 1024
BRAIN_MAX_BYTES = 16 * 1024 * 1024
MAX_POSTED_FRAMES = 24
THUMB_MIN_BYTES = 64 * 1024
THUMB_CACHE_MAX = 64
ARTIFACTS_MAX_FILES = 300  # files listed from one conversation's artifacts folder
BRAIN_ALLOWED_EXT = {
    ".md": "text/markdown; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
    ".pdf": "application/pdf",
    ".json": "application/json; charset=utf-8",
}
FRAME_ALLOWED_EXT = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}
BRAIN_TEXT_EXT = {".md", ".txt", ".csv", ".html", ".json", ".svg"}
BRAIN_RASTER_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
SHOT_RE = re.compile(
    r"^\s*(?:[-*]\s*)?screenshot:\s*`?(/[^\s`|]+\.(?:png|jpe?g|webp|gif))`?\s*(?:\|\s*(.+?))?\s*$",
    re.I | re.M,
)
ROLE_WORKER_RE = re.compile(r"^(?:narrator|monitor)(?:-\d+)?$", re.I)
MONITOR_NAME_RE = re.compile(r"^monitor(?:-\d+)?$", re.I)
QUOTA_RE = re.compile(r"quota|resource_exhausted|rate.?limit|\b429\b", re.I)
STALL_TAG_RE = re.compile(r"\[stall\]", re.I)
_THUMB_CACHE = collections.OrderedDict()
_THUMB_LOCK = threading.Lock()


def artifacts_state_path():
    return os.path.join(STATE, "artifacts.json")


def notify_state_path():
    return os.path.join(STATE, "notify_state.json")


def _decode_header_text(val):
    if val is None:
        return None
    text = str(val)
    if "%" in text:
        try:
            return unquote(text)
        except Exception:
            pass
    try:
        return text.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text


_AGENT_EMBED_RE = re.compile(r"<agent-embed\b[^>]*>.*?</agent-embed>|<agent-embed\b[^>]*/\s*>", re.I | re.S)
_FENCED_CODE_RE = re.compile(r"```[^\n]*\n.*?```|~~~[^\n]*\n.*?~~~", re.S)
_MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_TABLE_SEP_RE = re.compile(r"^\s*\|?(?:\s*:?-{3,}:?\s*\|)+\s*:?-{3,}:?\s*\|?\s*$", re.M)
_HEADING_RE = re.compile(r"^\s*#{1,6}\s+", re.M)
_BLOCKQUOTE_RE = re.compile(r"^\s*>\s?", re.M)
_LIST_PREFIX_RE = re.compile(r"^\s*[-*+]\s+", re.M)
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_BOLD_ITALIC_RE = re.compile(r"\*\*\*(.+?)\*\*\*")
_BOLD_STAR_RE = re.compile(r"\*\*(.+?)\*\*")
_BOLD_UNDER_RE = re.compile(r"(?<!\w)__(.+?)__(?!\w)")
_ITALIC_STAR_RE = re.compile(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)")
_ITALIC_UNDER_RE = re.compile(r"(?<!\w)_(?!\s)(.+?)(?<!\s)_(?!\w)")
_STRIKE_RE = re.compile(r"~~(.+?)~~")
_FORBIDDEN_SEP_RE = re.compile(r"\s*[\u00b7|\uff5c]\s*")


def folder_label(cwd):
    if not cwd or not isinstance(cwd, str):
        return None
    base = os.path.basename(cwd.rstrip("/\\"))
    return base or None


def clean_notification_text(text, max_len=NOTIFY_BODY_MAX):
    """Strip Markdown and embeds for concise push notification body text (no middle dot or pipe)."""
    if not text or not isinstance(text, str):
        return ""
    out = _AGENT_EMBED_RE.sub(" [Chart] ", text)
    out = re.sub(r"`(@[A-Za-z][\w-]*[A-Za-z0-9])`", r"\1", out)  # agents write `@id`: the same as @id
    out = board_links(out)  # an agent's @id reads as its name, as in the app
    out = _FENCED_CODE_RE.sub(" [Code] ", out)
    out = _MD_IMAGE_RE.sub(lambda m: (m.group(1).strip() or "[Image]"), out)
    out = _MD_LINK_RE.sub(r"\1", out)
    out = _TABLE_SEP_RE.sub("", out)
    # Strip outer table pipes before replacing inner pipes with commas
    cleaned_lines = []
    for line in out.splitlines():
        s = line.strip()
        if s.startswith("|") and s.endswith("|") and len(s) >= 2:
            s = s[1:-1].strip()
        cleaned_lines.append(s)
    out = "\n".join(cleaned_lines)
    out = _HEADING_RE.sub("", out)
    out = _BLOCKQUOTE_RE.sub("", out)
    out = _LIST_PREFIX_RE.sub("", out)
    out = _INLINE_CODE_RE.sub(r"\1", out)
    out = _BOLD_ITALIC_RE.sub(r"\1", out)
    out = _BOLD_STAR_RE.sub(r"\1", out)
    out = _BOLD_UNDER_RE.sub(r"\1", out)
    out = _ITALIC_STAR_RE.sub(r"\1", out)
    out = _ITALIC_UNDER_RE.sub(r"\1", out)
    out = _STRIKE_RE.sub(r"\1", out)
    out = out.replace("`", "")
    out = _FORBIDDEN_SEP_RE.sub(", ", out)
    out = re.sub(r"(?:,\s*){2,}", ", ", out)
    out = " ".join(out.split()).strip(" ,")
    if len(out) > max_len:
        out = out[: max_len - 1].rstrip(" ,") + "…"
    return out


def _iso_utc(ts):
    try:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(float(ts)))
    except (TypeError, ValueError, OSError):
        return ""


def _artifact_kind(name):
    ext = os.path.splitext(str(name or ""))[1].lower()
    if ext == ".md":
        return "markdown"
    if ext == ".html":
        return "html"
    if ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"):
        return "image"
    return "file"


def _parse_artifact_metadata(raw):
    """Normalize ArtifactMetadata (dict or JSON string, PascalCase or camelCase)."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    if not isinstance(raw, dict):
        return None
    out = {}
    if "UserFacing" in raw or "userFacing" in raw:
        out["userFacing"] = bool(raw.get("UserFacing") if "UserFacing" in raw else raw.get("userFacing"))
    if "RequestFeedback" in raw or "requestFeedback" in raw:
        out["requestFeedback"] = bool(raw.get("RequestFeedback") if "RequestFeedback" in raw else raw.get("requestFeedback"))
    summary = raw.get("Summary") if "Summary" in raw else raw.get("summary")
    if isinstance(summary, str):
        out["summary"] = summary.strip()
    updated = raw.get("UpdatedAt") if "UpdatedAt" in raw else raw.get("updatedAt")
    if isinstance(updated, str) and updated.strip():
        out["updatedAt"] = updated.strip()
    return out


def _extract_brain_rel(path_str, sid=None):
    """Extract a safe relative path inside brain/<sid>/ from an absolute file path."""
    if not isinstance(path_str, str) or not path_str.strip():
        return None
    norm = path_str.strip().replace("\\", "/")
    if "\x00" in norm:
        return None
    rel = None
    if sid and valid_sid(sid):
        marker = "/brain/%s/" % sid
        idx = norm.find(marker)
        if idx >= 0:
            rel = norm[idx + len(marker):]
    if rel is None:
        m = re.search(r"/brain/([^/]+)/(.+)$", norm)
        if m and (not sid or m.group(1) == sid):
            rel = m.group(2)
    if not rel:
        return None
    segs = [s for s in rel.split("/") if s != ""]
    if not segs or any(s in (".", "..") for s in segs):
        return None
    if segs[0] in (".system_generated", ".user_uploaded", "scratch"):
        return None
    return "/".join(segs)


def _file_etag(st, thumb=False):
    mtime_ns = getattr(st, "st_mtime_ns", int(st.st_mtime * 1e9))
    return '"%x-%x%s"' % (mtime_ns, st.st_size, "-t" if thumb else "")


def _etag_matches(header_val, etag):
    if not header_val or not etag:
        return False
    norm_target = etag.strip()
    if norm_target.startswith("W/"):
        norm_target = norm_target[2:].strip()
    for part in str(header_val).split(","):
        token = part.strip()
        if token == "*":
            return True
        if token.startswith("W/"):
            token = token[2:].strip()
        if token == norm_target:
            return True
    return False


def _make_thumbnail(real_path, st, raw_bytes, mime):
    """Downscale large raster images with macOS sips; fall back cleanly to raw bytes."""
    ext = os.path.splitext(real_path)[1].lower()
    if ext not in BRAIN_RASTER_EXT or len(raw_bytes) <= THUMB_MIN_BYTES:
        return raw_bytes, mime
    key = (real_path, getattr(st, "st_mtime_ns", int(st.st_mtime * 1e9)), st.st_size)
    with _THUMB_LOCK:
        cached = _THUMB_CACHE.get(key)
        if cached is not None:
            _THUMB_CACHE.move_to_end(key)
            return cached
    tmp_path = None
    try:
        fd, tmp_path = tempfile.mkstemp(prefix="runner-thumb-", suffix=".jpg")
        os.close(fd)
        r = subprocess.run(
            ["/usr/bin/sips", "-Z", "480", "-s", "format", "jpeg", "-s", "formatOptions", "78",
             real_path, "--out", tmp_path],
            capture_output=True, timeout=8,
        )
        if r.returncode == 0 and os.path.isfile(tmp_path):
            with open(tmp_path, "rb") as f:
                tdata = f.read()
            if tdata and len(tdata) < len(raw_bytes):
                res = (tdata, "image/jpeg")
                with _THUMB_LOCK:
                    _THUMB_CACHE[key] = res
                    if len(_THUMB_CACHE) > THUMB_CACHE_MAX:
                        _THUMB_CACHE.popitem(last=False)
                return res
    except (OSError, subprocess.SubprocessError):
        pass
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
    return raw_bytes, mime


def _expand_home(p):
    if not p:
        return HOME
    if p == "~":
        return HOME
    if p.startswith("~/"):
        return os.path.join(HOME, p[2:])
    return os.path.expanduser(p)


def _parse_worktree_cwd(cwd):
    if not cwd or _worktrees is None:
        return None
    return _worktrees.parse_worktree_path(cwd, home=Path(HOME))


def _is_worktree_cwd(cwd):
    return _parse_worktree_cwd(cwd) is not None


def ensure_session_worktree(cwd, agent=None, repo=None):
    """If cwd targets ~/worktrees/<agent>/<repo> (or repo is given for an agent), ensure a valid
    git worktree exists there via the internal worktrees module. Falls back to DEFAULT_WORKSPACE
    only when the base repo itself is missing on disk."""
    if _worktrees is None:
        return _expand_home(cwd) if cwd else DEFAULT_WORKSPACE
    parsed = _parse_worktree_cwd(cwd)
    wt_agent = (parsed[0] if parsed else None) or (str(agent).strip() if agent else None)
    wt_repo = (str(repo).strip() if repo else None) or (parsed[1] if parsed else None)
    if not (wt_agent and wt_repo and (parsed is not None or repo)):
        return _expand_home(cwd) if cwd else DEFAULT_WORKSPACE
    try:
        wt_path, _ = _worktrees.ensure_worktree(wt_agent, wt_repo, home=Path(HOME))
        return str(wt_path)
    except _worktrees.WorktreeError as e:
        log("ensure_worktree failed for", wt_agent, wt_repo, ":", e)
        if "base repo not found" in str(e):
            os.makedirs(DEFAULT_WORKSPACE, exist_ok=True)
            return DEFAULT_WORKSPACE
        raise


def now():
    return time.time()


# The runner's flight recorder: its log lines, every HTTP request and every telemetry event of the
# last few minutes, in memory only. A bug report (`save_report`) takes the seconds around it.
RECENT = collections.deque(maxlen=4000)
STARTED = time.time()


def log(*args):
    RECENT.append((time.time(), "log", {"text": " ".join(str(a) for a in args)[:2000]}))
    print(time.strftime("%H:%M:%S"), *args, flush=True)


# --- Events ---------------------------------------------------------------------------------


class Events:
    """A numbered log of changes that clients follow over SSE."""

    def __init__(self):
        self.cond = threading.Condition()
        self.items = []  # (seq, dict)
        self.seq = 0
        self.boot = uuid.uuid4().hex[:8]  # a new boot means the client must reload

    def emit(self, kind, **data):
        with self.cond:
            self.seq += 1
            data["type"] = kind
            data["seq"] = self.seq
            self.items.append((self.seq, data))
            if len(self.items) > EVENT_KEEP:
                del self.items[: len(self.items) - EVENT_KEEP]
            self.cond.notify_all()
            return True

    def since_v(self, seq, timeout):
        deadline = time.monotonic() + timeout
        with self.cond:
            while True:
                if self.items and seq < self.items[0][0] - 1:
                    return None, self.seq  # fell off the log: reload
                matched = [d for s, d in self.items if s > seq]
                if matched:
                    return matched, self.seq
                rem = deadline - time.monotonic()
                if rem <= 0:
                    return [], self.seq
                self.cond.wait(rem)

    def since(self, seq, timeout):
        batch, _ = self.since_v(seq, timeout)
        return batch


EVENTS = Events()


# --- Telemetry ------------------------------------------------------------------------------


class Telemetry:
    """Timings and failures from the runner and agy, in one SQLite table kept 15 days. The app's own events go to
    swarmd since 2026-12-03 (swarmd/src/telemetry.ts); rows from the app here are older, or from a swarmd before that.

    Query it with sqlite3 ~/.local/share/agentix/telemetry.db "select ..." or, for every machine and the app at once,
    over HTTP through swarmd: GET /v1/telemetry?kind=&src=&session=&since=&limit= and GET /v1/telemetry/summary?hours=24.
    """

    KEEP_DAYS = 15
    FLUSH_BATCH = 50
    FLUSH_INTERVAL = 5.0
    MAX_BUFFER = 5000

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.db = None
        self.last_prune = 0.0
        self.buffer = []
        self.last_flush = time.monotonic()

    def _open(self):
        if self.db is None:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            self.db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None, timeout=5.0)
            self.db.execute("pragma busy_timeout=5000")
            av = self.db.execute("pragma auto_vacuum").fetchone()
            if not av or av[0] != 2:  # 2 == INCREMENTAL
                self.db.execute("pragma auto_vacuum=INCREMENTAL")
                av2 = self.db.execute("pragma auto_vacuum").fetchone()
                if not av2 or av2[0] != 2:
                    try:
                        self.db.execute("vacuum")
                    except sqlite3.Error as e:
                        log("telemetry vacuum failed", e)
            self.db.execute("pragma journal_mode=wal")
            self.db.execute("create table if not exists events (id integer primary key, t real not null,"
                            " src text not null, kind text not null, session text, ms real, data text)")
            self.db.execute("create index if not exists events_t on events(t)")
            self.db.execute("create index if not exists events_kind on events(kind, t)")
        return self.db

    def _flush_locked(self):
        if not self.buffer:
            self.last_flush = time.monotonic()
            return
        rows = self.buffer
        self.buffer = []
        db = None
        try:
            db = self._open()
            db.execute("begin")
            db.executemany("insert into events (t, src, kind, session, ms, data) values (?, ?, ?, ?, ?, ?)",
                           [(t, src, kind, session, ms, json.dumps(data, ensure_ascii=False) if data else None)
                            for t, src, kind, session, ms, data in rows])
            db.execute("commit")
            self.last_flush = time.monotonic()
            if now() - self.last_prune > 3600:
                self.last_prune = now()
                cur = db.execute("delete from events where t < ?", (now() - self.KEEP_DAYS * 86400,))
                if cur.rowcount:
                    db.execute("pragma incremental_vacuum(200)")
        except sqlite3.Error as e:
            if db is not None and db.in_transaction:
                try:
                    db.execute("rollback")
                except sqlite3.Error:
                    pass
            # Re-queue failed rows up to MAX_BUFFER so transient locks don't lose telemetry.
            keep = (rows + self.buffer)[-self.MAX_BUFFER:]
            self.buffer = keep
            log("telemetry write failed", e)

    def flush(self):
        with self.lock:
            self._flush_locked()

    def add(self, rows, flush=False):
        """rows: (t, src, kind, session, ms, data dict)."""
        if not rows:
            return
        with self.lock:
            self.buffer.extend(rows)
            if len(self.buffer) > self.MAX_BUFFER:
                del self.buffer[: len(self.buffer) - self.MAX_BUFFER]
            if flush or len(self.buffer) >= self.FLUSH_BATCH or (time.monotonic() - self.last_flush) >= self.FLUSH_INTERVAL:
                self._flush_locked()

    def record(self, kind, session=None, ms=None, src="runner", **data):
        RECENT.append((now(), kind, dict(data, src=src, session=session, ms=None if ms is None else round(ms, 1))))
        self.add([(now(), src, kind, session, None if ms is None else round(ms, 1), data)])

    def query(self, q):
        def one(name, default=None):
            return (q.get(name) or [default])[0]
        where, args = ["t >= ?"], [float(one("since") or now() - 86400)]
        if one("until"):
            where.append("t < ?")
            args.append(float(one("until")))
        for col in ("kind", "session"):
            if one(col):
                where.append("%s = ?" % col)
                args.append(one(col))
        if one("src"):
            where.append("src like ?")
            args.append(one("src") + "%")
        limit = min(int(one("limit") or 500), 5000)
        with self.lock:
            self._flush_locked()
            rows = self._open().execute("select t, src, kind, session, ms, data from events where %s order by t desc limit ?"
                                        % " and ".join(where), args + [limit]).fetchall()
        return [dict({"t": t, "src": src, "kind": kind, "session": session, "ms": ms}, **json.loads(data or "{}"))
                for t, src, kind, session, ms, data in rows]

    def summary(self, hours):
        """Per kind and source: count, and the median, p95 and max of ms where there is one."""
        with self.lock:
            self._flush_locked()
            rows = self._open().execute("select src, kind, ms from events where t >= ?",
                                        (now() - hours * 3600,)).fetchall()
        groups = {}
        for src, kind, ms in rows:
            g = groups.setdefault((src.split("/")[0] if "/" in src else src, kind), [0, []])
            g[0] += 1
            if ms is not None:
                g[1].append(ms)
        out = []
        for (src, kind), (n, values) in sorted(groups.items()):
            row = {"src": src, "kind": kind, "count": n}
            if values:
                values.sort()
                row.update(p50=values[len(values) // 2], p95=values[min(len(values) - 1, int(len(values) * 0.95))],
                           max=values[-1])
            out.append(row)
        return {"hours": hours, "kinds": out}


TELEMETRY = Telemetry(os.path.join(STATE, "telemetry.db"))
atexit.register(lambda: TELEMETRY.flush())


class AgyLog:
    """Follow agy's own log (log/acp-server-*.log) and keep its warnings, errors, retries and
    cancels in telemetry. The same message repeated within a minute is counted, not stored again."""

    PATTERN = re.compile(r"^([IWEF])\d{4} (\d\d:\d\d:\d\d)\.\d+\s+\d+ ([\w.]+:\d+)\] (.*)")
    KEEP_INFO = re.compile(r"retrying|Cancel requested|FAILED|stream reading error|"
                           r"context deadline exceeded|timed out|TIMEOUT|disconnect|unavailable|RESOURCE_EXHAUSTED|"
                           r"quota|429|503|500", re.I)
    SKIP = re.compile(r"Monitor \w+ FINISHED: triggered=false, reason=\"(?!Failed)|\.worktrees/|Stream goroutine exited")

    def __init__(self):
        self.seen = {}  # key -> (first time, count)

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def _newest(self):
        folder = os.path.join(DIRS["cli"], "log")
        try:
            names = [n for n in os.listdir(folder) if n.startswith("acp-server-") and n.endswith(".log")]
        except OSError:
            return None
        return os.path.join(folder, max(names)) if names else None

    def _run(self):
        path, f = None, None
        while True:
            try:
                newest = self._newest()
                if newest and newest != path:
                    if f:
                        f.close()
                    path, f = newest, open(newest, "r", errors="replace")
                    f.seek(0, os.SEEK_END)  # only what happens from now on
                if f:
                    for line in f.readlines():
                        self._line(line.rstrip("\n"))
                self._flush_repeats()
            except Exception:
                log("agy log follow failed", traceback.format_exc())
                path, f = None, None
            time.sleep(2)

    def _line(self, line):
        m = self.PATTERN.match(line)
        if not m:
            return
        level, _, where, msg = m.groups()
        if level == "I" and not self.KEEP_INFO.search(msg):
            return
        if self.SKIP.search(msg):
            return
        sid = re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", msg)
        key = (level, where, re.sub(r"[0-9a-f]{8}-[0-9a-f-]{27}|\d+(\.\d+)?", "#", msg)[:200])
        first = self.seen.get(key)
        if first and now() - first[0] < 60:
            first[1] += 1
            return
        self.seen[key] = [now(), 0]
        TELEMETRY.record("agy_log", session=sid.group(0) if sid else None, src="agy", level=level, where=where,
                         msg=msg[:1000])

    def _flush_repeats(self):
        for key, (t, n) in list(self.seen.items()):
            if now() - t >= 60:
                if n:
                    TELEMETRY.record("agy_log_repeat", src="agy", level=key[0], where=key[1], msg=key[2], count=n)
                del self.seen[key]


AGY_LOG = AgyLog()


# --- ACP client -----------------------------------------------------------------------------


class AcpError(Exception):
    pass


def agy_log_dir(account=None):
    """Where the agy processes of an account write their logs (each account has its own, see agyaccount.py)."""
    return os.path.join(agyaccount.home(account), ".gemini", "antigravity-cli", "log")


def agy_started_offline(pid, log_dir=None):
    """agy's log for that process shows its startup fetch of the account's flags failed."""
    log_dir = log_dir or AGY_LOG_DIR
    try:
        names = [n for n in os.listdir(log_dir) if n.startswith("acp-server-") and n.endswith("-%d.log" % pid)]
    except OSError:
        return False
    for name in names:
        try:
            with open(os.path.join(log_dir, name), errors="replace") as f:
                if any(AGY_OFFLINE_RE.search(line) for line in f):
                    return True
        except OSError:
            pass
    return False


class Acp:
    """One `agy acp` process started in one folder, restarted when it dies (until stopped).

    agy runs under agyhost.py, started detached in its own session, and the runner talks to it over
    a Unix socket: restarting the runner leaves agy and its running turns alone, and the new runner
    connects to the same host again, taking over its handshake and the conversations it loaded."""

    def __init__(self, on_notify, on_request, cwd=None, kind="agy", account=None, adopted=False):
        self.cwd = cwd or HOME
        self.kind = kind  # "agy", or "claude": claude-agent-acp (Claude Code over ACP), one per account
        # Both engines have accounts now: a Claude host is one per account, an agy host one per
        # (account, folder). `account` is the engine id (claude-code-2, antigravity-2).
        self.account = account if kind == "claude" else agyaccount.by_id(account)["id"]
        self.stopped = False
        self._detaching = False
        self._replaced = False
        self.used = now()
        self.on_notify = on_notify
        self.on_request = on_request
        self.lock = threading.Lock()
        self.pending = {}  # id -> [event, result]
        self.next_id = 0
        self.sock = None
        self.pid = None  # agy's
        self.host_pid = None
        self.host_proc = None  # when this runner started the host: reaps it once it exits
        self.adopted = {}  # conversation id -> load result, for ones agy had loaded before we connected
        self.active_prompts = {}  # conversation id -> prompt start ts for in-flight prompts inherited from a previous runner
        self.ready = threading.Event()
        self.generation = 0
        self.caps = {}
        self.binary = None  # (mtime, size) of the agy file the running process was started from
        self.account_dir = ""  # the Claude account slot the host signs in with (CLAUDE_SECURESTORAGE_CONFIG_DIR)
        self.account_home = ""  # the HOME an agy host signs in with (the account's login, see agyaccount.py)
        self.commands = None  # the fullest command list agy sent for this folder (what a new chat gets)
        self.session_commands = {}  # conversation id -> the list agy sent for it
        self.offline_starts = 0  # starts in a row whose flags fetch failed
        self.started = 0.0  # when the running agy started (its schedules live in it and die with it)
        self._adopted = bool(adopted)  # True when reconnecting to a host left running by a previous runner
        # Antigravity keeps loaded trajectories in RAM even after session/close; track which sessions this
        # host process has held or had invalidated by another host so we never overwrite newer SQLite steps.
        self.touched_sessions = set()
        self.stale_sessions = set()
        # Conversations that left this process (another account, an import over it) with crons or timers still armed
        # in it: agy's session/close and session/cancel leave them running here (app-bugs#152).
        self.departed = set()

    def alive(self):
        return bool(self.pid) and pid_alive(self.pid)

    def active_prompt_since(self, sid):
        with self.lock:
            val = self.active_prompts.get(sid)
        return val if isinstance(val, (int, float)) else None

    def _host_alive(self):
        if self.host_proc is not None and self.host_proc.pid == self.host_pid:
            return self.host_proc.poll() is None
        return bool(self.host_pid) and pid_alive(self.host_pid)

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def restart(self):
        """Stop agy; _run starts it again from the binary now on disk."""
        if self.host_pid:
            with contextlib.suppress(OSError):
                os.kill(self.host_pid, signal.SIGTERM)

    def detach(self):
        """Disconnect cleanly during runner shutdown without terminating agyhost or its running turns."""
        self._detaching = True
        self.stopped = True
        self.ready.clear()
        with self.lock:
            sock, self.sock = self.sock, None
        if sock:
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)
            with contextlib.suppress(OSError):
                sock.close()

    def stop(self):
        """Stop agy for good (an idle folder's process)."""
        self.stopped = True
        self.restart()

    def _run(self):
        while not self.stopped:
            started = now()
            connected = False
            connect_failed = False
            try:
                reader = self._connect()
                connected = True
                reader.join()
                if not (self._detaching or self._replaced):
                    log("agy acp exited", self.cwd)
                    TELEMETRY.record("agy_exit", uptime=round(now() - started), generation=self.generation)
            except Exception:
                connect_failed = True
                if not (self._detaching or self._replaced):
                    log("agy acp failed", traceback.format_exc())
                    TELEMETRY.record("agy_exit", error=traceback.format_exc()[-500:])
            self.ready.clear()
            with self.lock:
                sock, self.sock = self.sock, None
                self.active_prompts.clear()
                for slot in self.pending.values():
                    slot[1] = {"error": {"message": "agy restarted"}}
                    slot[0].set()
                self.pending.clear()
            if sock:
                with contextlib.suppress(OSError):
                    sock.close()
            if self._detaching or self._replaced:
                if self._replaced:
                    log("agy acp handed off to newer runner", self.cwd)
                self.stopped = True
                self.pid = self.host_pid = self.host_proc = None
                self.adopted = {}
                return
            if connect_failed and self._host_alive():
                # Startup/handshake failed while the host is still alive: end it so a wedged host
                # is not left running next to the retry. Never kill a healthy live host on disconnect.
                self.restart()
                for _ in range(50):
                    if not self._host_alive():
                        break
                    time.sleep(0.2)
            elif connected and self._host_alive() and self.alive():
                # Socket dropped while agyhost and its engine process are still alive (e.g. an older
                # agyhost without replaced-event support handed off to a new runner): never kill it.
                log("agy acp socket closed while host still alive, leaving host running", self.cwd, "pid", self.pid)
                if not self.stopped:
                    time.sleep(3)
                continue
            self.pid = self.host_pid = self.host_proc = None
            self.adopted = {}
            if self.kind == "agy" and not self.stopped and self.started:
                STORE.rearm_later(self, self.started)
            STORE.on_acp_exit(self)
            if not self.stopped:
                time.sleep(3)

    def _connect(self):
        """Connect to this folder's host, starting it (and agy) when there is none, and get agy
        ready. Returns the thread reading the connection, which ends when agy does."""
        with ACP_SPAWN_LOCK:  # two processes opening agy's databases at once race each other
            if self._detaching or self.stopped:
                raise AcpError("detaching")
            t0 = now()
            path = claude_socket(self.account) if self.kind == "claude" else acp_socket(self.cwd, self.account)
            sock = acp_connect(path)
            spawned = sock is None
            if spawned:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                # agy makes the folder it starts in a workspace of every conversation it serves,
                # next to each conversation's own; starting it in that folder leaves exactly one.
                spawn_cwd = self.cwd if os.path.isdir(self.cwd) else HOME
                cmd = [sys.executable, AGYHOST, self.cwd, path] + (CLAUDE_ACP if self.kind == "claude" else [])
                env = claude_env(self.account) if self.kind == "claude" else agyaccount.env(self.account, base={**ENV, **_load_dotenv()})
                self.host_proc = subprocess.Popen(
                    cmd, cwd=spawn_cwd, env=env, stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                self.host_pid = self.host_proc.pid
                for _ in range(100):
                    time.sleep(0.1)
                    sock = acp_connect(path)
                    if sock is not None:
                        break
                else:
                    raise AcpError("agyhost did not start in " + self.cwd)
            f = sock.makefile("rb")
            hello = json.loads(f.readline() or b"{}").get("agyhost") or {}
            if not hello.get("pid"):
                sock.close()
                raise AcpError("agyhost sent no hello")
            with self.lock:
                if self._detaching or self.stopped:
                    sock.close()
                    raise AcpError("detaching")
                self.sock = sock
                raw_active = hello.get("active_prompts")
                if isinstance(raw_active, dict):
                    self.active_prompts = {str(k): float(v or now()) for k, v in raw_active.items() if k}
                elif isinstance(raw_active, list):
                    self.active_prompts = {str(k): now() for k in raw_active if k}
                else:
                    self.active_prompts = {}
            self.pid, self.host_pid = hello["pid"], hello.get("host")
            self.binary = tuple(hello["binary"]) if hello.get("binary") else None
            # A host from before it said so started without an account slot of ours, as the one on 2026-12-03 that
            # kept signing in with a used-up account for hours after claude-accounts.json named another.
            self.account_dir = hello.get("account_dir") or ""
            self.account_home = hello.get("home") or ""
            self.started = now() if spawned else float(hello.get("started") or now())
            self.generation += 1
            reader = threading.Thread(target=self._read, args=(f,), daemon=True)
            reader.start()
            init = hello.get("init")
            if init is not None and not spawned:
                self.adopted = dict(hello.get("sessions") or {})
                with self.lock:
                    self.touched_sessions.update(self.adopted.keys())
                log("agy acp taken over in", self.cwd, "pid", self.pid, "conversations", len(self.adopted),
                    "active", len(self.active_prompts))
                TELEMETRY.record("agy_adopt", generation=self.generation, sessions=len(self.adopted),
                                 active=len(self.active_prompts))
            else:
                with self.lock:
                    self.touched_sessions.clear()
                    self.stale_sessions.clear()
                    self.departed.clear()
                init = self.call("initialize", {"protocolVersion": 1, "clientCapabilities": {
                    "fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False,
                    # Without this agy's ask_question falls back to asking in chat and the tool hangs.
                    "elicitation": {"form": {}}}}, ready=False) or {}
                if self.kind == "claude":
                    pass  # Claude Code signs in with its own login (the keychain); nothing to authenticate here
                else:
                    self.call("authenticate", {"methodId": "oauth-personal"}, ready=False)
                    time.sleep(6)  # creating a conversation in the first seconds races agy's own startup
                if self.kind == "agy" and agy_started_offline(self.pid, agy_log_dir(self.account)) and self.offline_starts < AGY_OFFLINE_RETRIES:
                    self.offline_starts += 1
                    log("agy acp started offline, starting again", self.cwd, self.offline_starts)
                    TELEMETRY.record("agy_offline", generation=self.generation, attempt=self.offline_starts)
                    self.restart()
                    return reader
                self.offline_starts = 0
            self.caps = (init.get("agentCapabilities") or {}).get("promptCapabilities") or {}
            log(self.kind, "acp ready in", self.cwd, "generation", self.generation)
            TELEMETRY.record("agy_ready", ms=(now() - t0) * 1000, generation=self.generation)
            self.ready.set()
            return reader

    def wrong_account(self):
        """A host signing in with another account than the config now gives this one: a Claude keychain slot,
        or the HOME an agy host holds its Google login in. A host from before it reported its home says
        nothing, and is left alone."""
        if not self.ready.is_set():
            return False
        if self.kind == "claude":
            return self.account_dir != (claude_account_by_id(self.account)["dir"] or "")
        return bool(self.account_home) and self.account_home != agyaccount.home(self.account)

    def take_adopted(self, sid):
        """The load result of a conversation agy already had loaded when we connected (once)."""
        self.ready.wait(120)
        with self.lock:
            return self.adopted.pop(sid, None)

    def _read(self, f):
        try:
            for line in f:
                self._dispatch(line)
        except OSError:
            pass

    def _dispatch(self, line):
        try:
            msg = json.loads(line)
        except ValueError:
            return
        try:
            ev = msg.get("agyhost_event")
            if ev == "replaced":
                self._replaced = True
                self.stopped = True
                return
            if ev == "prompt_done":
                sid = msg.get("sessionId")
                if sid:
                    with self.lock:
                        self.active_prompts.pop(sid, None)
                    STORE.on_adopted_prompt_done(sid, msg.get("error"))
                return
            if "method" in msg and "id" in msg:
                threading.Thread(target=self._answer, args=(msg,), daemon=True).start()
            elif "method" in msg:
                params = msg.get("params") or {}
                update = params.get("update") or {}
                if update.get("sessionUpdate") == "available_commands_update":
                    cmds = clean_commands(update.get("availableCommands"))
                    if params.get("sessionId"):
                        self.session_commands[params["sessionId"]] = cmds
                    if len(cmds) >= len(self.commands or []):
                        self.commands = remember_commands(cmds)
                self.on_notify(msg["method"], params)
            elif "id" in msg:
                with self.lock:
                    slot = self.pending.pop(msg["id"], None)
                if slot:
                    slot[1] = msg
                    slot[0].set()
        except Exception:
            log("acp message failed", traceback.format_exc())

    def _answer(self, msg):
        try:
            result = self.on_request(msg["method"], msg.get("params") or {})
            self._send({"jsonrpc": "2.0", "id": msg["id"], "result": result})
        except Exception as e:
            try:
                self._send({"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32603, "message": str(e)}})
            except AcpError:
                pass

    def _send(self, obj):
        data = (json.dumps(obj, ensure_ascii=False) + "\n").encode()
        with self.lock:
            sock = self.sock
            if sock is None:
                raise AcpError("agy is not running")
            try:
                sock.sendall(data)
            except (OSError, ValueError, AttributeError) as e:
                raise AcpError("agy send failed: %s" % e)

    def notify(self, method, params):
        if not self.ready.wait(120):
            raise AcpError("agy is not ready")
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def call(self, method, params, timeout=600, ready=True):
        if ready and not self.ready.wait(120):
            raise AcpError("agy is not ready")
        slot = [threading.Event(), None]
        with self.lock:
            self.next_id += 1
            rid = self.next_id
            self.pending[rid] = slot
        t0 = now()
        sid = params.get("sessionId")
        try:
            self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        except Exception as e:
            with self.lock:
                self.pending.pop(rid, None)
            if not isinstance(e, AcpError):
                e = AcpError(str(e))
            TELEMETRY.record("acp_error", session=sid, ms=(now() - t0) * 1000, method=method, error=str(e)[:500])
            raise e
        if not slot[0].wait(timeout):
            with self.lock:
                self.pending.pop(rid, None)
            TELEMETRY.record("acp_error", session=sid, ms=(now() - t0) * 1000, method=method, error="timed out")
            raise AcpError("%s timed out" % method)
        msg = slot[1]
        if method == "session/prompt" and sid:
            with self.lock:
                self.active_prompts.pop(sid, None)
        ms = (now() - t0) * 1000
        if "error" in msg:
            error = msg["error"].get("message") or json.dumps(msg["error"])
            TELEMETRY.record("acp_error", session=sid, ms=ms, method=method, error=error[:500])
            raise AcpError(error)
        if ms > 3000 and method != "session/prompt":  # a prompt's time is in the prompt event
            TELEMETRY.record("acp_slow", session=sid, ms=ms, method=method)
        return msg.get("result")


def agy_binary():
    try:
        st = os.stat(AGY[0])
        return (st.st_mtime, st.st_size)
    except OSError:
        return None


ACP_SPAWN_LOCK = threading.Lock()
AGYHOST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "agyhost.py")
ACP_SOCKETS = os.path.join(STATE, "acp")


def acp_socket(folder, account=None):
    """The Unix socket of a folder's agyhost (short: macOS caps socket paths at 104 bytes). The default
    account keeps the plain folder hash, so the hosts a previous runner left running are still adopted."""
    aid = agyaccount.by_id(account)["id"]
    key = folder if aid == AGY_DEFAULT else "%s\0%s" % (aid, folder)
    return os.path.join(ACP_SOCKETS, hashlib.sha1(key.encode()).hexdigest()[:16] + ".sock")


def acp_connect(path):
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.connect(path)
        return sock
    except OSError:
        sock.close()
        return None


def pid_alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return True


# --- The composer's / and @ menus --------------------------------------------------------------
#
# agy announces its slash commands (/goal, /plan, /compact ...) and every skill it loaded for the
# folder (built-in, plugin, ~/.gemini and the workspace's .agents/skills) in an ACP
# available_commands_update after each session/new and session/load. Typing "/name text" runs
# it, as in the TUI. Its panel commands (/model, /resume, /config ...) are TUI-only and not listed.
# A mention is agy's own syntax, @[/absolute/path]: sent as a resource_link it comes back in
# the stored message as that same text, and agy tells the model the item is a file or folder.


def clean_commands(raw):
    seen, out = set(), []
    for c in raw or []:
        name = str((c or {}).get("name") or "").strip().lstrip("/")
        if not name or name in seen:
            continue
        seen.add(name)
        hint = ((c.get("input") or {}).get("hint") if isinstance(c.get("input"), dict) else "") or ""
        out.append({"name": name, "description": str(c.get("description") or "").strip(), "hint": hint})
    return out


def remember_commands(out):
    if out:
        try:
            _atomic_write_json(COMMANDS_CACHE, out)
        except Exception:
            pass
    return out


def agy_commands(sid=None, folder=None):
    """What agy offers this conversation: the list it sent for it (agy narrows it per
    conversation), else the
    fullest list of the process for its folder, without starting one; else any process's list,
    or the last one saved."""
    procs = {(a.account, a.cwd): a for a in ACP.procs()}
    if sid:
        for a in procs.values():
            if sid in a.session_commands:
                return a.session_commands[sid]
    k = STORE.acp_key(sid, folder) if sid else AcpPool.key(folder)
    own = procs.get(k)
    if own is not None and own.commands:
        return own.commands
    home = procs.get(AcpPool.key(HOME, k[0]))
    for a in [home] + list(procs.values()):
        if a is not None and a.commands:
            return a.commands
    try:
        with open(COMMANDS_CACHE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


class _PoolReady:
    def __init__(self, pool):
        self.pool = pool

    def is_set(self):
        """Every running process can take calls (an empty pool starts one on demand)."""
        return all(a.ready.is_set() for a in self.pool.procs())


class AcpPool:
    """One `agy acp` per folder. A single agy process gives every conversation it serves the
    workspaces of all the others it ever opened (and the folder it started in), so each one would
    read every folder's AGENTS.md and a swarm could not share or branch its workspace. Here each
    folder has its own process, started in that folder; a worker always goes to its coordinator's
    process, where agy runs it. A process whose conversations are all idle for IDLE is stopped (the
    home folder's stays: new chats without a folder and the quota come from it)."""

    IDLE = 1800
    WORKTREE_IDLE = 600

    def __init__(self, on_notify, on_request):
        self.on_notify = on_notify
        self.on_request = on_request
        self.lock = threading.Lock()
        self.by_folder = {}
        self.ready = _PoolReady(self)

    def procs(self):
        with self.lock:
            return list(self.by_folder.values())

    @staticmethod
    def key(folder, account=None):
        """What identifies one agy process: its folder and the account it is signed in with. Two accounts
        in the same folder are two processes, each with its own Google login. A key passes through, so
        callers that already have one need not take it apart."""
        if isinstance(folder, tuple):
            return folder
        if isinstance(account, str) and account.strip():
            hit = agyaccount.find(account.strip())
            aid = hit["id"] if hit is not None else account.strip()
        elif isinstance(account, dict) and account.get("id"):
            aid = str(account["id"])
        else:
            aid = agyaccount.by_id(None)["id"]
        return (aid, os.path.realpath(folder or HOME))

    def get(self, folder, adopted=False, account=None):
        if not isinstance(folder, tuple) and account is not None and agyaccount.find(account) is None:
            raise AcpError("Antigravity 账号 %s 未在当前机器配置，拒绝回退到默认账号" % account)
        k = self.key(folder, account)
        if agyaccount.find(k[0]) is None:
            raise AcpError("Antigravity 账号 %s 未在当前机器配置，拒绝回退到默认账号" % k[0])
        with self.lock:
            a = self.by_folder.get(k)
            if a is None:
                a = self.by_folder[k] = Acp(self.on_notify, self.on_request, cwd=k[1], account=k[0], adopted=adopted)
                a.start()
        a.used = now()
        return a

    def detach_all(self):
        for a in self.procs():
            a.detach()

    def for_session(self, sid, cwd=None):
        if STORE.is_claude(sid):
            return CLAUDE.get((STORE.claude.get(sid) or {}).get("account"))
        return self.get(STORE.acp_folder(sid, cwd), account=STORE.agy_account_of(sid))

    def start(self):
        self.adopt()
        threading.Thread(target=self._reap, daemon=True).start()

    def adopt(self):
        """Take over the agy processes a previous runner left running, one per folder."""
        try:
            names = [n for n in os.listdir(ACP_SOCKETS) if n.endswith(".sock")]
        except OSError:
            return
        for name in names:
            path = os.path.join(ACP_SOCKETS, name)
            sock = acp_connect(path)
            if sock is None:
                with contextlib.suppress(OSError):
                    os.unlink(path)
                continue
            try:
                sock.settimeout(5)
                hello = json.loads(sock.makefile("rb").readline() or b"{}").get("agyhost") or {}
            except (OSError, ValueError):
                hello = {}
            finally:
                sock.close()
            # The account a surviving host belongs to is the one whose socket path it answers on.
            account = next((a["id"] for a in agyaccount.accounts()
                            if hello.get("cwd") and acp_socket(os.path.realpath(hello["cwd"]), a["id"]) == path), None)
            if account is not None:
                self.get(hello["cwd"], adopted=True, account=account)

    def call(self, method, params, timeout=600, ready=True, account=None):
        sid = params.get("sessionId")
        a = self.for_session(sid, params.get("cwd")) if sid else self.get(params.get("cwd"), account=account)
        if params.get("cwd") and params["cwd"] != a.cwd and self.key(params["cwd"])[1] == a.cwd:
            # The folder as the process sees it (/tmp is /private/tmp): spelled two ways it would be
            # two workspaces, and a shared worker would get a copy of each.
            params = dict(params, cwd=a.cwd)
        return a.call(method, params, timeout=timeout, ready=ready)

    def notify(self, method, params):
        return self.for_session(params.get("sessionId")).notify(method, params)

    @property
    def caps(self):
        for a in self.procs():
            if a.caps:
                return a.caps
        return {}

    def stale(self):
        """Some process runs an older agy than the one on disk."""
        disk = agy_binary()
        return disk is not None and any(a.binary and a.binary != disk for a in self.procs())

    def restart(self):
        for a in self.procs():
            a.restart()

    def stop_if_idle(self, k):
        """Stop a worktree agy host at once once its worker is archived and nothing else uses it."""
        if not _is_worktree_cwd(k[1]):
            return False
        sessions = STORE._folder_sessions(k)
        if any((not x.archived) or x.working or x.pending or x.question or STORE._in_turn(x) for x in sessions):
            return False
        with self.lock:
            a = self.by_folder.get(k)
            if a is None:
                return False
            if a.started and STORE.folder_armed(k, a.started):
                return False
            del self.by_folder[k]
        log("agy acp worktree archived, stopping", k)
        a.stop()
        return True

    def _reap(self):
        while True:
            time.sleep(60)
            try:
                for k, a in list(self.by_folder.items()):
                    idle = self.WORKTREE_IDLE if _is_worktree_cwd(k[1]) else self.IDLE
                    if k[1] in (self.key(HOME)[1], self.key(DEFAULT_WORKSPACE)[1]) or now() - a.used < idle or not STORE.folder_idle(k, idle):
                        continue
                    if a.started and STORE.folder_armed(k, a.started):
                        continue  # stopping it would end the crons and timers its conversations set
                    log("agy acp idle, stopping", k)
                    with self.lock:
                        if self.by_folder.get(k) is a:
                            del self.by_folder[k]
                    a.stop()
                self._recycle()
                self._evict()
            except Exception:
                log("acp reap failed", traceback.format_exc())

    def _evict(self):
        """A process still running crons or timers of conversations that left it, or that were archived, would go on
        writing their SQLite next to whichever process serves them now and split their steps (app-bugs#152): restart
        it once nothing else is at work in it. Conversations still in it with crons armed are asked to set them
        again (`rearm_later`)."""
        for k, a in list(self.by_folder.items()):
            if a.stopped or not a.ready.is_set() or not a.host_pid:
                continue
            gone = STORE.departed_crons(a)
            if not gone or not STORE.folder_quiet(k, a.started, schedules=False):
                continue
            log("agy acp holds schedules of conversations that left it, restarting", k, sorted(gone))
            TELEMETRY.record("agy_evict", conversations=len(gone))
            with a.lock:
                a.departed.clear()
            a.restart()

    # agy keeps what it read for a conversation after `session/close` (the ~/Projects/work host stayed at 3.7 GB
    # with every conversation closed, 2026-12-03): one grown past RECYCLE_BYTES is restarted once nothing is at work
    # in it, at most every RECYCLE_EVERY. Its conversations load again on their next prompt; crons and timers armed
    # in it end with it, and `rearm_later` asks each of those conversations to set them again (a watcher folder
    # always has some armed, so waiting for none kept that host at 4 GB).
    RECYCLE_BYTES = 1536 * 1024 * 1024
    RECYCLE_EVERY = 2 * 3600

    def _recycle(self):
        if not hasattr(self, "recycled"):
            self.recycled = {}
        for k, a in list(self.by_folder.items()):
            if a.stopped or not a.ready.is_set() or not a.pid or now() - self.recycled.get(k, 0) < self.RECYCLE_EVERY:
                continue
            size = process_footprint(a.pid)
            if size < self.RECYCLE_BYTES or not STORE.folder_quiet(k, a.started, schedules=False):
                continue
            self.recycled[k] = now()
            log("agy acp at %d MB with nothing at work, restarting" % (size >> 20), k)
            TELEMETRY.record("agy_recycle", mb=size >> 20, uptime=round(now() - (a.started or now())))
            a.restart()


class AgyUpdater:
    """agy (and claude) update themselves only when their interactive CLI starts; `agy acp` never checks, so the copy
    under the runner stayed on whatever the last terminal session installed. Run `agy update` every
    6 hours, and once the binary on disk differs from the one the running acp came from, restart
    acp as soon as no conversation has been at work for 10 minutes."""

    CHECK = 6 * 3600
    QUIET = 600

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        last = now() - self.CHECK + 300  # first check five minutes after start
        while True:
            time.sleep(60)
            try:
                if now() - last >= self.CHECK:
                    last = now()
                    r = subprocess.run([AGY[0], "update"], env=ENV, capture_output=True, text=True, timeout=600)
                    lines = (r.stdout + r.stderr).strip().splitlines()
                    log("agy update:", lines[-1] if lines else r.returncode)
                    # Claude Code the same way: `claude -p` under the ACP adapter never updates itself
                    # (2.1.284 stayed for two months and hung on read-only Bash commands). New Claude
                    # conversations start the new binary; running ones keep theirs.
                    r = subprocess.run([CLAUDE_ENV["CLAUDE_CODE_EXECUTABLE"], "update"], env=CLAUDE_ENV,
                                       capture_output=True, text=True, timeout=600)
                    lines = (r.stdout + r.stderr).strip().splitlines()
                    log("claude update:", lines[-1] if lines else r.returncode)
                if ACP.stale() and STORE.idle_for(self.QUIET):
                    log("agy binary changed: restarting acp on", agy_version())
                    TELEMETRY.record("agy_update", version=agy_version())
                    ACP.restart()
                    time.sleep(60)  # let the new process come up before looking again
            except Exception:
                log("agy update failed", traceback.format_exc())


# --- Antigravity's conversation files --------------------------------------------------------
#
# Every conversation is a SQLite file, <data dir>/conversations/<id>.db, whose `steps` table
# holds one protobuf message per step. The schema is not published; the field numbers below
# were read off real conversations (agy 1.5, Antigravity 2.33) and are the same in both apps.


def _varint(data, c, i):
    """The rest of a varint whose first byte `c` (>= 0x80) was read; returns (value, next index)."""
    v, shift = c & 0x7F, 7
    while True:
        c = data[i]
        i += 1
        v |= (c & 0x7F) << shift
        if c < 0x80:
            return v, i
        shift += 7


def pb(data):
    """Decode one protobuf message into [(field, value)]; value is an int or bytes."""
    out, i, n = [], 0, len(data)
    append = out.append
    while i < n:
        key = data[i]
        i += 1
        if key >= 0x80:
            key, i = _varint(data, key, i)
        wire = key & 7
        if wire == 2:
            size = data[i]
            i += 1
            if size >= 0x80:
                size, i = _varint(data, size, i)
            v = data[i:i + size]
            if len(v) != size:
                raise ValueError("truncated")
            i += size
        elif wire == 0:
            v = data[i]
            i += 1
            if v >= 0x80:
                v, i = _varint(data, v, i)
        elif wire == 1:
            v = data[i:i + 8]
            i += 8
        elif wire == 5:
            v = data[i:i + 4]
            i += 4
        else:
            raise ValueError("wire type %d" % wire)
        append((key >> 3, v))
    return out


def subagent_role(raw):
    """The role agy's parent gave a subagent it invoked ("Backend Perf Engineer"), from the conversation's
    summary (field 17.8.2; 17.8.1 is its type, `self` or `research`, which is also `agent_name`)."""
    return Msg(raw).msg(17, 8).str(2) or None


class Msg:
    """Lenient access to a decoded message: missing or malformed parts read as empty. Each message is
    decoded once: a field's first value and the message inside it are kept for the next lookup."""

    __slots__ = ("fields", "_first", "_kids")

    def __init__(self, data):
        try:
            self.fields = pb(data) if isinstance(data, (bytes, bytearray)) else []
        except (ValueError, IndexError):
            self.fields = []
        self._first = self._kids = None

    def all(self, n):
        return [v for f, v in self.fields if f == n]

    def raw(self, n):
        first = self._first
        if first is None:
            first = self._first = {f: v for f, v in reversed(self.fields)}
        return first.get(n)

    def msg(self, *path):
        m = self
        for n in path:
            kids = m._kids
            if kids is None:
                kids = m._kids = {}
            sub = kids.get(n)
            if sub is None:
                sub = kids[n] = Msg(m.raw(n))
            m = sub
        return m

    def msgs(self, n):
        return [Msg(v) for v in self.all(n)]

    def str(self, *path):
        v = self.msg(*path[:-1]).raw(path[-1])
        if isinstance(v, (bytes, bytearray)):
            return v.decode("utf-8", "replace")
        return ""

    def int(self, *path):
        v = self.msg(*path[:-1]).raw(path[-1])
        return v if isinstance(v, int) else 0


def first_text(data, depth=0):
    """The first readable string inside a message whose shape is not known."""
    try:
        fields = pb(data) if data and depth < 5 else []
    except (ValueError, IndexError):
        fields = []
    if fields and all(0 < f < 1000 for f, _ in fields):
        for _, v in fields:
            if isinstance(v, (bytes, bytearray)) and v:
                t = first_text(v, depth + 1)
                if t:
                    return t
        return ""
    try:
        text = bytes(data).decode("utf-8")
    except UnicodeDecodeError:
        return ""
    return text if all(c.isprintable() or c in "\n\t\r" for c in text) else ""


def clip(text, n):
    return text if len(text) <= n else text[:n] + "\n…"


def sniff_mime(data, fallback="application/octet-stream"):
    if isinstance(data, (bytes, bytearray)):
        if data.startswith(b"\xff\xd8\xff"):
            return "image/jpeg"
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png"
        if data.startswith((b"GIF87a", b"GIF89a")):
            return "image/gif"
        if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return "image/webp"
        if len(data) >= 12 and data[4:8] == b"ftyp" and data[8:12] in (b"heic", b"heix", b"hevc", b"mif1", b"msf1"):
            return "image/heic"
    return "application/octet-stream" if fallback is None else fallback


def image_size(data):
    """(width, height) as displayed, read from an image's header (PNG, GIF, JPEG with its EXIF
    orientation, WebP, HEIC), or None. The app sizes a picture's box from it before the bytes load."""
    try:
        b = bytes(data[:262144])
        if b.startswith(b"\x89PNG\r\n\x1a\n") and b[12:16] == b"IHDR":
            return struct.unpack(">II", b[16:24])
        if b.startswith((b"GIF87a", b"GIF89a")):
            return struct.unpack("<HH", b[6:10])
        if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
            chunk = b[12:16]
            if chunk == b"VP8X":
                return 1 + int.from_bytes(b[24:27], "little"), 1 + int.from_bytes(b[27:30], "little")
            if chunk == b"VP8L":
                v = int.from_bytes(b[21:25], "little")
                return 1 + (v & 0x3FFF), 1 + ((v >> 14) & 0x3FFF)
            if chunk == b"VP8 ":
                w, h = struct.unpack("<HH", b[26:30])
                return w & 0x3FFF, h & 0x3FFF
        if b.startswith(b"\xff\xd8"):
            i, size, rotated = 2, None, False
            while i + 9 < len(b) and size is None:
                if b[i] != 0xFF:
                    i += 1
                    continue
                marker = b[i + 1]
                if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7 or marker == 0xFF:
                    i += 1 if marker == 0xFF else 2
                    continue
                length = struct.unpack(">H", b[i + 2:i + 4])[0]
                if marker == 0xE1 and b[i + 4:i + 10] == b"Exif\0\0":
                    t = b[i + 10:i + 2 + length]
                    end = "<" if t[:2] == b"II" else ">"
                    ifd = struct.unpack(end + "I", t[4:8])[0]
                    for k in range(struct.unpack(end + "H", t[ifd:ifd + 2])[0]):
                        e = t[ifd + 2 + 12 * k:ifd + 14 + 12 * k]
                        if struct.unpack(end + "H", e[:2])[0] == 0x0112:
                            rotated = struct.unpack(end + "H", e[8:10])[0] in (5, 6, 7, 8)
                if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    h, w = struct.unpack(">HH", b[i + 5:i + 9])
                    size = (h, w) if rotated else (w, h)
                i += 2 + length
            return size
        if b[4:8] == b"ftyp":
            # Each grid tile has its own `ispe`; the whole picture is the largest.
            sizes, at = [], b.find(b"ispe")
            while at > 0:
                sizes.append(struct.unpack(">II", b[at + 8:at + 16]))
                at = b.find(b"ispe", at + 4)
            if sizes:
                w, h = max(sizes, key=lambda wh: wh[0] * wh[1])
                at = b.find(b"irot")
                if at > 0 and b[at + 4] & 1:
                    w, h = h, w
                return w, h
    except (struct.error, IndexError, ValueError):
        pass
    return None


_IMAGE_META = {}


def image_meta(data, cache_key=None):
    """`w`, `h` and `key` (a hash of the bytes, for the app's picture cache) of an image, for a media item."""
    if cache_key is not None and cache_key in _IMAGE_META:
        return _IMAGE_META[cache_key]
    if not isinstance(data, (bytes, bytearray)) or not data:
        return {}
    out = {"key": hashlib.sha256(data).hexdigest()[:24]}
    size = image_size(data)
    if size and size[0] > 0 and size[1] > 0:
        out["w"], out["h"] = int(size[0]), int(size[1])
    if cache_key is not None:
        if len(_IMAGE_META) > 2000:
            _IMAGE_META.clear()
        _IMAGE_META[cache_key] = out
    return out


def image_file_meta(path):
    try:
        st = os.stat(path)
        key = (path, st.st_mtime_ns, st.st_size)
        if key in _IMAGE_META:
            return _IMAGE_META[key]
        with open(path, "rb") as f:
            return image_meta(f.read(), key)
    except OSError:
        return {}


def valid_sid(sid):
    return (isinstance(sid, str) and bool(sid)
            and "/" not in sid and "\\" not in sid and "\x00" not in sid
            and sid not in (".", "..") and os.path.basename(sid) == sid)


def mime_ext(mime):
    return {
        "image/jpeg": "jpg",
        "image/png": "png",
        "image/gif": "gif",
        "image/webp": "webp",
        "image/heic": "heic",
    }.get((mime or "").lower(), "bin")


def clean_filename(name, default="file"):
    raw = str(name or "").replace("\\", "/")
    base = os.path.basename(raw).strip()
    base = "".join(c for c in base if ord(c) >= 32 and c != "\x7f")
    if not base or base in (".", ".."):
        return default
    return base


def within_dir(root, path):
    try:
        root_real = os.path.realpath(root)
        target_real = os.path.realpath(path)
        if os.path.commonpath([root_real, target_real]) == root_real and target_real != root_real:
            return target_real
    except (OSError, ValueError):
        pass
    return None


def item_fallback_label(item):
    media = item.get("media") or []
    if media:
        return "Image" if len(media) == 1 else "%d images" % len(media)
    atts = item.get("attachments") or []
    if atts:
        return "Attachment" if len(atts) == 1 else "%d attachments" % len(atts)
    return ""


STEP_STATUS = {3: "done", 4: "failed", 5: "done", 6: "canceled", 7: "failed", 12: "canceled"}
# agy's own CLI hints appended to a model answer, such as
# "Run /swarm board (default shortcut alt+s) to open the live board."
CLI_HINT = re.compile(r"\s*^Run /[^\n]*\(default shortcut [^)\n]*\)[^\n]*$", re.M)


def strip_cli_hints(text):
    return CLI_HINT.sub("", text).strip()


# Swarms once carried a coordinator prompt (coordinator.md) inside their first message between these
# tags. Old transcripts still hide that block; the runner does not touch ~/.gemini/config/rules/.
COORDINATOR_OPEN, COORDINATOR_CLOSE = "<swarm-coordinator-mode>", "</swarm-coordinator-mode>"
COORDINATOR_BLOCK = re.compile(r"\s*%s.*?%s\s*" % (re.escape(COORDINATOR_OPEN), re.escape(COORDINATOR_CLOSE)), re.S)


def strip_coordinator_prompt(text):
    return COORDINATOR_BLOCK.sub("\n\n", text).strip() if COORDINATOR_OPEN in text else text


# Blocks the agent reads and the transcript, previews and titles do not show: the app's "Send Audio as
# Attachment" note at the end of a voice message, and the runner's <sent-at> line with the time the user sent it.
HIDDEN_BLOCK = re.compile(r"\s*<(voice-recording|sent-at)>.*?</\1>\s*", re.S)
SENT_ZONE = "Asia/Shanghai"


def strip_hidden_blocks(text):
    if "<voice-recording>" not in text and "<sent-at>" not in text:
        return text
    return HIDDEN_BLOCK.sub("\n\n", text).strip()


def sent_at_block(ts):
    """The line that tells the agent when the user sent a message (the runner gets it within a second of Send)."""
    t = datetime.datetime.fromtimestamp(ts, ZoneInfo(SENT_ZONE))
    return "<sent-at>%s (%s)</sent-at>" % (t.strftime("%Y-%m-%d %H:%M"), SENT_ZONE)


# agy's CortexStepStatus: 1 pending, 2 running, 8 generating, 9 waiting, 11 queued are still going;
# 3 done, 4 invalid, 5 cleared, 6 canceled, 7 error, 12 interrupted are over. agy marks a long
# conversation's old prefix CLEARED (5) once it falls out of the context: those steps are finished.
DONE = (3, 4, 5, 6, 7, 12)
TOOL_ICONS = {"run_command": "terminal", "read_file": "description", "write_file": "edit", "edit_file": "edit",
              "search_web": "search", "read_url": "globe", "execute_url": "globe", "webview_browser": "globe",
              "swarm": "robot_2", "invoke_subagent": "robot_2", "manage_subagents": "robot_2", "post_message": "send",
              "send_message": "send", "read_board": "forum", "swarm_wait": "timer", "schedule": "schedule",
              "manage_task": "task_alt", "ask_question": "help"}
QUIET_TOOLS = ("swarm_wait", "schedule")  # running for hours while the agent is idle
BOARD_TOOLS = ("post_message", "send_message", "read_board", "swarm_wait", "schedule")
RECENT_STEPS = 5


def member_recent(s):
    """A live member's newest few steps for the swarm map's member card: its thoughts and tool
    calls, leaving out talk on the board and waiting (the map shows those as lines)."""
    out = []
    for it in reversed(s.db_items):
        if len(out) >= RECENT_STEPS:
            break
        if it.get("kind") == "thought" and it.get("text"):
            out.append({"kind": "thought", "text": clip(it["text"], 220), "ts": it.get("ts")})
        elif it.get("kind") == "tool":
            t = it.get("tool") or {}
            if t.get("name") in BOARD_TOOLS:
                continue
            running = t.get("status") != "done"
            text = (t.get("doing") if running else t.get("done")) or ("%s %s" % (t.get("verb") or t.get("name") or "", t.get("summary") or "")).strip()
            if text:
                out.append({"kind": "tool", "text": clip(text, 160), "icon": t.get("icon"), "ts": it.get("ts"), "running": running})
    out.reverse()
    return out
ANSWERED_AFTER = 10  # seconds a finished reply stands, with nothing after it, before the turn counts as idle
STREAM_QUIET = 6  # seconds without a new chunk after which streamed text counts as finished
# read_board's result: one "**#<seq> @<agent>**: <text>" paragraph per post. The app shows these
# as the board card's rows, so they are parsed here rather than out of Markdown in the page.
BOARD_POST = re.compile(r"^\*\*#(\d+) @([^*\n]+)\*\*:[ \t]*", re.M)
BOARD_DONE = re.compile(r"\A(?:@[\w.-]+[ \t]*)*\[done\]", re.I)
BOARD_POST_MAX = 1200  # a post in a slim transcript: enough to read an opened board card
DETAIL_SHORT = 600
DETAIL_FULL = 60000
SLIM_TOOL_KEYS = ("name", "status", "verb", "icon", "summary", "doing", "done", "act", "detail", "member", "post", "title", "posts", "artifact", "steps")
SLIM_THOUGHT_MAX = 600
MEMBER_POST_PREVIEW_MAX = 240


def board_posts(text, limit=BOARD_POST_MAX):
    """The posts in a read_board result, oldest first."""
    marks = list(BOARD_POST.finditer(text or ""))
    out = []
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        body = text[m.end():end].strip()
        if not body:
            continue
        out.append({"seq": int(m.group(1)), "agent": m.group(2).strip(),
                    "text": clip(body, limit), "done": bool(BOARD_DONE.match(body))})
    return out


def slim_item(item):
    """Strip large StepDetail-only fields for fast transcript list loading."""
    kind = item.get("kind")
    if kind == "tool":
        out = dict(item)
        tool = item.get("tool")
        if isinstance(tool, dict):
            keys = SLIM_TOOL_KEYS + (("args", "output") if tool.get("name") == "ask_question" else ())
            # An answered question shows as a card in the transcript: it needs the questions and the answers.
            out["tool"] = {k: tool[k] for k in keys if k in tool}
        return out
    if kind == "thought" and not item.get("live"):
        return dict(item, text=slim_thought(item.get("text") or ""))
    return item


THOUGHT_GLUE = re.compile(r"([^\n])(\*\*[^*\n]+\*\*\n\n)")
THOUGHT_HEAD = re.compile(r"^\s*\*\*[^*\n]+\*\*\s*$")


def thought_sections(text):
    """A thought's paragraphs, the way the app's live area splits them (thoughtSections in app.js): at
    each **heading** line when there are any, else at blank lines. Streamed chunks can glue a heading
    onto the sentence before it."""
    lines = THOUGHT_GLUE.sub("\\1\n\n\\2", text.replace("\r\n", "\n").replace("\r", "\n")).split("\n")
    heads = any(THOUGHT_HEAD.match(ln) for ln in lines)
    sections, cur = [], []
    for ln in lines:
        if THOUGHT_HEAD.match(ln) if heads else (not ln.strip() and any(c.strip() for c in cur)):
            if any(c.strip() for c in cur):
                sections.append("\n".join(cur).strip())
            cur = []
        cur.append(ln)
    if any(c.strip() for c in cur):
        sections.append("\n".join(cur).strip())
    return sections


def slim_thought(text):
    """A saved thought for the transcript list: one paragraph per section, its heading or its opening
    (enough for the first sentence), so the live area keeps one line per paragraph after the thought is
    saved instead of collapsing to the first."""
    out = []
    for sec in thought_sections(text):
        first = sec.split("\n", 1)[0]
        if THOUGHT_HEAD.match(first):
            out.append(first.strip())
        else:
            out.append(sec if len(sec) <= SLIM_THOUGHT_MAX else sec[:SLIM_THOUGHT_MAX].rstrip() + "…")
    return "\n\n".join(out)


CHECKLIST_STATUSES = ("pending", "in_progress", "done", "skipped", "failed")


def checklist_steps(raw):
    """update_steps' list (agy 1.5.18+): the whole ordered checklist, each call replacing the last."""
    out = []
    for st in raw if isinstance(raw, list) else []:
        if not isinstance(st, dict):
            continue
        title = " ".join(str(st.get("title") or "").split())
        if not title:
            continue
        status = str(st.get("status") or "").lower()
        out.append({"title": clip(title, 160), "status": status if status in CHECKLIST_STATUSES else "pending"})
    return out[:20]



# Agentix board agents (swarmd's agents; their conversations are ordinary ones here). The app draws an
# Antigravity swarm's talk in its own way: the board card, the spawn card, messages from members. A board
# agent's tools and its wake-up input say the same things, so they are turned into those shapes here.
# The board's tools as each engine names them: Claude Code (given the server per conversation, or by the agentix
# plugin), Antigravity given it per conversation. Through the plugin agy calls them with call_mcp_tool (board_args).
# The board's tools as each engine names them: Claude Code's mcp__agentix__post, as a plugin's server
# (mcp__plugin_agentix_agentix__post) or as the claude.ai connector (mcp__claude_ai_agentix__post), and agy's
# mcp_agentix_80ae67c1_post.
AGENTIX_TOOL = re.compile(r"(?:mcp__(?:plugin_[\w-]*_|claude_ai_)?agentix__|mcp_agentix_(?:[0-9a-f]{6,}_)?)(\w+)\Z")
TOOL_USE_ERROR = re.compile(r"<tool_use_error>\s*(?:Error:\s*)?(.*?)\s*(?:</tool_use_error>|\Z)", re.S)
# Standing instructions injected by a hook: every MCP server's (mcp-instructions), and before 2026-12-01 the
# board's own (agentix-instructions). The app never shows them.
INSTRUCTIONS_TAGS = ("<mcp-instructions>", "<agentix-instructions>")
AGENTIX_INSTRUCTIONS = re.compile(r"\s*<(mcp|agentix)-instructions>.*?</\1-instructions>\s*", re.S)
# How swarmd begins the input a board agent is woken with: Markdown since 2026-11-30, YAML before.
AGENTIX_WAKE = ("New posts for you on the board", "# New board posts for you")
# Whatever reaches a conversation as input is a user turn to its engine, whoever sent it. Only the user's own messages
# are his: the runner writes down every prompt it delivers for someone else (a board wake, its own notices), by
# conversation, and the transcript shows those as what they are. the user's messages come from the app, which sends
# no `by`, or are typed in agy itself.
AUTHORED = os.path.join(STATE, "authored.json")
AUTHORED_KEEP = 400
_authored, _authored_lock = None, threading.Lock()


def prompt_key(text):
    return hashlib.sha1(" ".join((text or "").split()).encode("utf-8", "replace")).hexdigest()[:20]


def _authored_map():
    global _authored
    if _authored is None:
        try:
            with open(AUTHORED) as f:
                _authored = {k: dict(v) for k, v in json.load(f).items() if isinstance(v, dict)}
        except (OSError, ValueError, TypeError):
            _authored = {}
    return _authored


def remember_author(sid, text, by):
    """`by` sent `text` to conversation `sid`: "board" (swarmd waking a board agent), "brief" (the first posts of a new
    agent, its brief first) or "runner" (its own notices)."""
    if not (sid and by and text):
        return
    with _authored_lock:
        m = _authored_map()
        mine = m.setdefault(sid, {})
        mine.pop(prompt_key(text), None)
        mine[prompt_key(text)] = by
        while len(mine) > AUTHORED_KEEP:
            mine.pop(next(iter(mine)))
        try:
            _atomic_write_json(AUTHORED, m)
        except OSError as e:
            log("authored: write failed", e)


def author_of(sid, text):
    if not sid:
        return None
    with _authored_lock:
        return _authored_map().get(sid, {}).get(prompt_key(text))


# The runner's own notices to an agent (the move onto the board) begin with this; older ones were sent before
# the ledger above existed.
RUNNER_NOTE = "[agentix] "
# The characters before an @id that make it something else (a word, a path, an address) are ASCII only:
# Chinese runs straight into a mention (回帖@parser) and `\w` would take the character before it for a word.
BOARD_LINK = re.compile(r"\(conversation://([a-z0-9][a-z0-9-]*)\)|(?<![A-Za-z0-9_/`\[@])@([a-z0-9](?:[a-z0-9-]*[a-z0-9])?)")
# Code (fenced blocks and inline code) stays literal: an agent quotes an id there on purpose.
CODE_SPAN = re.compile(r"```[\s\S]*?(?:```|$)|`[^`\n]*`")


def board_links(text):
    """`text` with every @id of a board agent as a link to its conversation, outside code."""
    out, last = [], 0
    for m in CODE_SPAN.finditer(text):
        out.append(BOARD_LINK.sub(board_link, text[last:m.start()]))
        out.append(m.group(0))
        last = m.end()
    out.append(BOARD_LINK.sub(board_link, text[last:]))
    return "".join(out)


def yaml_posts(text):
    """The posts in swarmd's YAML (a `read` result, or the input a board agent is woken with), oldest first."""
    posts, cur, block = [], None, None
    for line in (text or "").split("\n"):
        if block is not None:
            if line.startswith("      ") or not line.strip():
                block.append(line[6:])
                continue
            cur["text"], block = "\n".join(block).strip("\n"), None
        # A post of the reader's own channel is `seq: 12`, one of another channel `ref: channel#12` (a woken agent's
        # input names every post that way).
        m = re.match(r"  - (?:seq: (\d+)|ref: \"?([\w.-]+)#(\d+)\"?)\s*\Z", line)
        if m:
            cur = {"seq": int(m.group(1) or m.group(3))}
            if m.group(2):
                cur["channel"] = m.group(2)
            posts.append(cur)
            continue
        m = re.match(r"    (\w+):(?: (.*))?\Z", line)
        if cur is None or not m:
            cur = None if line and not line.startswith(" ") else cur
            continue
        key, value = m.group(1), m.group(2) or ""
        if value in ("|-", "|"):
            block = []
            continue
        if value.startswith('"'):
            try:
                value = json.loads(value)
            except ValueError:
                pass
        cur[key] = value
    if block is not None:
        cur["text"] = "\n".join(block).strip("\n")
    return [p for p in posts if p.get("text")]


POST_HEAD = re.compile(r"## (?:([\w.-]+))?#(\d+)(?: (.*))?\Z")
POST_FROM = re.compile(r"From (\S+?)(?: to (.+?))?, \d{4}-\d\d-\d\d \d\d:\d\d\Z")


def md_posts(text):
    """The posts in swarmd's Markdown (a `read` result, or the input a board agent is woken with), oldest first: each
    is a `## #12 title` (or `## channel#12 title`) heading, a `From a to b, time` line, a blank line and the text."""
    lines = re.sub(r"\n\nMore posts (?:follow|came)\b[^\n]*\Z", "", text or "").split("\n")
    posts, cur = [], None
    for i, line in enumerate(lines):
        head = POST_HEAD.match(line)
        source = head and i + 1 < len(lines) and POST_FROM.match(lines[i + 1])
        if source:
            cur = {"seq": int(head.group(2)), "from": source.group(1), "body": []}
            if source.group(2):
                cur["to"] = [t.strip() for t in source.group(2).split(",") if t.strip()]
            if head.group(1):
                cur["channel"] = head.group(1)
            if head.group(3):
                cur["title"] = head.group(3).strip()
            posts.append(cur)
        elif cur is not None and not (cur["body"] == [] and POST_FROM.match(line)):
            cur["body"].append(line)
    for p in posts:
        p["text"] = "\n".join(p.pop("body")).strip("\n")
    return [p for p in posts if p["text"]]


def agentix_posts(text):
    """The posts in a `read` result or a wake-up input, in either of the formats swarmd has written."""
    return md_posts(text) or yaml_posts(text)


def board_args(name, args):
    """A board tool call as (agentix tool, the arguments the agent gave it); None for any other tool."""
    if name == "call_mcp_tool" and "agentix" in str(args.get("ServerName") or ""):
        tool, args = str(args.get("ToolName") or ""), args.get("Arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                args = {}
    else:
        m = AGENTIX_TOOL.match(name or "")
        if not m:
            return None
        tool = m.group(1)
    return tool, {k: v for k, v in args.items() if k != "toolSummary"} if isinstance(args, dict) else {}


def board_call(name, args):
    """A board tool call as (tool, the Antigravity swarm tool the app draws it as, that tool's arguments);
    None for any other tool."""
    called = board_args(name, args)
    if not called:
        return None
    tool, args = called
    if tool == "post":
        return tool, "post_message", {"text": str(args.get("text") or ""), "title": str(args.get("title") or "")}
    if tool == "read":
        return tool, "read_board", {}
    if tool == "wait":
        return tool, "swarm_wait", {"since": args.get("since")}
    if tool == "spawn":
        return tool, "swarm", {"action": "add", "name": str(args.get("id") or args.get("name") or ""), "brief": str(args.get("brief") or ""),
                               "title": str(args.get("brief_title") or "")}
    if tool == "agents":
        return tool, "swarm", {"action": "status"}
    if tool == "update" and args.get("stop") in (True, "true"):
        return tool, "swarm", {"action": "kill", "name": str(args.get("agent") or "")}
    if tool == "update" and args.get("model"):
        return tool, "swarm", {"action": "model", "name": str(args.get("agent") or ""), "model": str(args["model"])}
    if tool == "update":
        title = args.get("brief_title") or args.get("title")
        return tool, "swarm", {"action": "title", "title": str(title)} if title else {"action": "update"}
    if tool in ("progress", "progress_step"):
        groups = args.get("groups") if isinstance(args.get("groups"), list) else []
        first = groups[0] if groups and isinstance(groups[0], dict) else {}
        return tool, "swarm", {"action": "progress", "title": str(first.get("title") or args.get("title") or "")}
    if tool == "read_conversation":
        return tool, "read_conversation", {"agent": str(args.get("agent") or "")}
    return None


def board_result(tool, shown, args, output, limit=BOARD_POST_MAX):
    """What a board tool's result adds to its row: the posts a read returned, the id a spawned agent got, and the
    one-line title of a post or of a spawned agent's brief."""
    if args.get("title") and tool in ("post", "spawn"):
        shown["title"] = clip(" ".join(str(args["title"]).split()), 160)
    if tool == "read":
        posts = [dict({"seq": p["seq"], "agent": p.get("from") or "", "text": clip(p["text"], limit), "done": False},
                      **({"title": p["title"]} if p.get("title") else {}))
                 for p in agentix_posts(output)]
        if posts:
            shown["posts"] = posts
    elif tool == "spawn":
        named = re.search(r"\bStarted (\S+) on |^(?:id|name): (\S+)", output or "", re.M)
        if named:  # the board may have numbered the id the caller asked for
            shown["member"] = args["name"] = named.group(1) or named.group(2)


def board_link(m):
    if m.group(1):
        return "(conversation://%s)" % STORE.board_names.get(m.group(1), m.group(1))
    name = m.group(2)
    sid = STORE.board_names.get(name)
    return "[%s](conversation://%s)" % (STORE.board_labels.get(name) or name, sid) if sid else m.group(0)


def board_input(item, sid=None):
    """A conversation's input as the transcript shows it. Only what the user wrote stays a user message (his bubble):
    the posts a board agent was woken with are messages from their senders, the runner's own notices are notes,
    and the standing instructions are not shown."""
    by = item.get("by")
    if "by" in item:
        item = {k: v for k, v in item.items() if k != "by"}
    text = item.get("text") or ""
    if any(tag in text for tag in INSTRUCTIONS_TAGS):
        text = AGENTIX_INSTRUCTIONS.sub("\n\n", text).strip()
    by = by or author_of(sid, text)
    if by == "runner" or text.startswith(RUNNER_NOTE):
        # The runner's own notice (agy restarted, set your schedules again) is a prompt: it wakes the agent and opens
        # a turn, so it comes as a System message like swarmd's. As a note it joined the turn before it, and the
        # NO_REPLY that ends its own turn hid the reply that turn had given the user (app-bugs#45, 2026-12-03).
        note = text[len(RUNNER_NOTE):] if text.startswith(RUNNER_NOTE) else text
        return [dict({k: v for k, v in item.items() if k not in ("media", "attachments")}, kind="inbox", text=note,
                     sender="agentix")]
    if by not in ("board", "brief") and not text.startswith(AGENTIX_WAKE):
        return [dict(item, text=text)] if text != item.get("text") else [item]
    out = []
    for i, p in enumerate(agentix_posts(text)):
        out.append(dict({k: item[k] for k in ("ts", "ord") if k in item}, id=item["id"] if not i else "%sp%d" % (item["id"], i),
                        kind="inbox", text=p["text"], sender=p.get("from") or "", seq=p["seq"],
                        **{k: p[k] for k in ("title", "channel") if p.get(k)}, **post_source(p),
                        **({"brief": True} if by == "brief" and not i else {})))
    # A board input whose posts cannot be read (a format this runner does not know yet) is still the board's.
    return out or [dict({k: item[k] for k in ("id", "ts", "ord") if k in item}, kind="inbox", text=text, sender="")]


def post_source(p):
    """What a post that woke an agent was, for the line the app shows above the turn: a wake-up the agent set itself
    (a post written for later and addressed only to itself). Any other post is just its sender's (swarmd's own
    notices come from `agentix`, which the app shows as System)."""
    sender = p.get("from") or ""
    return {"source": "wake"} if sender and p.get("to") == [sender] else {}


def step_items(idx, kind, status, payload, full=False, sid=None):
    """Transcript items for one step (`payload` is its bytes or their Msg). `full` keeps long tool output."""
    m = payload if isinstance(payload, Msg) else Msg(payload)
    ts = m.int(5, 1, 1)
    base = {"ts": ts, "ord": idx * 4}
    limit = DETAIL_FULL if full else DETAIL_SHORT
    if kind == 14:  # the user's message
        u = m.msg(19)
        text = strip_hidden_blocks(strip_coordinator_prompt(u.str(2).strip()))
        media = []
        for i, mm in enumerate(u.msgs(9)):
            disk_path = mm.str(5).strip()
            raw_name = mm.str(4) or os.path.basename(disk_path)
            raw_inline = mm.raw(2)
            raw_thumb = mm.raw(6)
            raw_bytes = raw_inline if isinstance(raw_inline, (bytes, bytearray)) and raw_inline else (
                raw_thumb if isinstance(raw_thumb, (bytes, bytearray)) else b"")
            mime = (mm.str(1).strip()
                    or sniff_mime(raw_bytes, "")
                    or mimetypes.guess_type(raw_name)[0]
                    or "application/octet-stream")
            name = clean_filename(raw_name, "")
            if not name:
                name = "image-%d.%s" % (i + 1, mime_ext(mime))
            base_url = "/v1/sessions/%s/media/s%d/%d" % (quote(sid, safe=""), idx, i) if sid else ""
            meta = {}
            if mime.startswith("image/"):
                if disk_path and os.path.isfile(disk_path):
                    meta = image_file_meta(disk_path)
                if not meta.get("key") and raw_inline:
                    meta = image_meta(bytes(raw_inline), ("inline", sid, idx, i, len(raw_inline)))
                if not meta.get("key") and raw_bytes:
                    meta = image_meta(bytes(raw_bytes), ("thumb", sid, idx, i, len(raw_bytes)))
            media.append({
                "id": "s%d-%d" % (idx, i),
                "name": name,
                "mime": mime,
                "url": base_url,
                "thumbUrl": (base_url + "?thumb=1") if base_url else "",
                **meta,
            })
        if not text and not media:
            return []
        item = dict(base, id="s%d" % idx, kind="user", text=text)
        if media:
            item["media"] = media
            item["attachments"] = [x["name"] for x in media]
        return board_input(item, sid)
    if kind == 15:  # the model's turn: thinking, answer, tool calls (each call has its own step)
        out = []
        thought, answer = m.str(20, 3).strip(), strip_no_reply_lines(strip_cli_hints(m.str(20, 1)))
        if thought:
            out.append(dict(base, id="s%dt" % idx, kind="thought", text=thought))
        if answer:
            out.append(dict(base, id="s%da" % idx, ord=idx * 4 + 1, kind="agent", text=answer))
        return out
    if kind == 132:  # a tool call and its result
        call = m.msg(5, 4)
        name = call.str(2)
        if name == "mcp" or not name:
            name = m.str(133, 2, 6) or name or "tool"
        if name == "ask_question":
            limit = DETAIL_FULL  # the transcript card parses the whole question list and every answer
        args = {}
        try:
            args = json.loads(call.str(3) or "{}")
        except ValueError:
            pass
        board = board_call(name, args)
        given = args
        if board:
            given = board_args(name, args)[1]
            name, args = board[1], board[2]
        result = m.msg(140, 2)
        render = result.msg(3)
        summary = first_text(render.raw(9) or b"")
        if summary.startswith("file://"):
            summary = os.path.basename(summary.split("\n")[0])
        if not summary:
            summary = str(args.get("toolSummary") or args.get("Role") or args.get("Description")
                          or args.get("CommandLine") or args.get("Path") or args.get("Query")
                          or args.get("ToolName") or args.get("action") or "")
            if summary.startswith("/"):
                summary = os.path.basename(summary)
        tool = {"name": name, "status": STEP_STATUS.get(status, "running"),
                "verb": render.str(5), "icon": render.str(6) or TOOL_ICONS.get(name.split("/")[-1], "build"),
                "summary": " ".join(summary.split())[:200]}
        desc = " ".join(str(args.get("toolSummary") or args.get("Role") or args.get("Description")
                            or args.get("description") or "").split())
        if desc:
            tool["desc"] = desc[:100]
        cmd = render.msg(10, 3)
        if cmd.fields:
            tool["command"] = clip(cmd.str(1), limit)
            tool["cwd"] = cmd.str(2)
            tool["output"] = clip(cmd.str(4).replace("\r\n", "\n"), limit)
            if tool["status"] == "done":
                tool["exit"] = cmd.int(3)
        else:
            detail = render.str(10, 1)
            # agy's display text for an MCP tool it calls directly (the agentix board's) repeats the arguments
            # ("**Arguments**" and a json fence, "**Result**" and a fence) and cuts long results; the result
            # itself is the step's plain result.
            if not detail or detail.startswith("**Arguments**"):
                detail = re.sub(r"\A(Created At: .*\n)?(Completed At: .*\n)?", "", result.str(1))
            tool["output"] = clip(detail, limit)
            shown = {k: v for k, v in given.items() if k not in ("toolSummary", "WaitMsBeforeAsync")}
            if shown:
                tool["args"] = clip(json.dumps(shown, ensure_ascii=False, indent=1), limit)
        if name == "update_steps":
            steps = checklist_steps(args.get("steps"))
            if steps:
                tool["steps"] = steps
        if name == "post_message":
            tool["post"] = clip(str(args.get("text") or ""), max(limit, BOARD_POST_MAX))
        if name == "read_board" and not cmd.fields:
            posts = board_posts(detail, max(limit, BOARD_POST_MAX))
            if posts:
                tool["posts"] = posts
        if name == "swarm" and args.get("action") == "add":
            tool["member"] = str(args.get("name") or "")
            # The brief is public (posted to the board as the coordinator) and is everything the
            # new member starts with, so the card shows it.
            tool["post"] = clip(str(args.get("brief") or ""), max(limit, BOARD_POST_MAX))
        if board:
            board_result(board[0], tool, args, tool.get("output") or "", max(limit, BOARD_POST_MAX))
        if name.split("/")[-1] in ("write_file", "edit_file") and "ArtifactMetadata" in args:
            am = _parse_artifact_metadata(args.get("ArtifactMetadata"))
            rel = _extract_brain_rel(args.get("Path") or args.get("path"), sid=sid)
            if am is not None and rel:
                tool["artifact"] = {
                    "name": os.path.basename(rel),
                    "relPath": rel,
                    "kind": _artifact_kind(rel),
                    "summary": am.get("summary") or "",
                    "userFacing": bool(am.get("userFacing", True)),
                    "requestFeedback": bool(am.get("requestFeedback", False)),
                    "url": ("/v1/sessions/%s/brain/%s" % (quote(sid, safe=""), quote(rel, safe="/"))) if sid else "",
                }
        # Field 5 holds the step's times: 6 when it started, 8 when it finished.
        start, end = m.msg(5, 6), m.msg(5, 8)
        if tool["status"] != "running" and start.int(1) and end.int(1):
            secs = (end.int(1) - start.int(1)) + (end.int(2) - start.int(2)) / 1e9
            if secs >= 0:
                tool["secs"] = round(secs, 2)
        try:
            r = tools.row(name, tool["verb"], tool["summary"], args, str(args.get("text") or ""), tool.get("output") or "")
            tool["icon"], tool["act"], tool["detail"] = r["icon"], r["act"], r["detail"]
            if tool.get("posts"):
                r["detail"] = tools.board_detail(tool["posts"])
                tool["detail"] = r["detail"]
            tool["doing"], tool["done"] = tools.sentence(r, True), tools.sentence(r)
        except Exception:
            pass  # the app falls back to agy's verb and summary
        error = m.str(31, 2)
        if error:
            tool["output"] = clip(error, limit)
            tool["status"] = "failed"
        return [dict(base, id="s%d" % idx, kind="tool", text="", tool=tool)]
    if kind == 101:  # something delivered to the agent: another agent's message, a timer, a notice
        note = m.msg(114)
        title, body = note.str(2, 1), note.str(2, 10, 1) or note.str(4, 4)
        if body.startswith("[swarm] new board message"):
            return []
        if any(tag in body for tag in INSTRUCTIONS_TAGS):  # standing instructions from a SessionStart hook
            return []
        if note.str(4, 3) == "system" or title == "System Message":
            # agy's own notice to the agent, such as "[Notice] All your subagents ... stopped due to
            # server restart. ...": show its first sentence, not the bare "System Message" title.
            text = re.sub(r"\A\[\w+\]\s*", "", body.strip())
            text = re.split(r"(?<=[.。])\s", text, maxsplit=1)[0]
            return [dict(base, id="s%d" % idx, kind="note", text=text)] if text else []
        if note.str(3) == "agent_message" or title.startswith("Message from"):
            sender = title[len("Message from"):].strip() or note.str(4, 3)
            # A subagent signs as "<role> (<type>)"; the role is the member's name (`swarm_detail`), while
            # the type (`self`, `research`) is shared by every subagent of that kind.
            named = re.fullmatch(r"(.+) \([\w.-]+\)", sender)
            if named:
                sender = named.group(1)
            item = dict(base, id="s%d" % idx, kind="inbox", text=body, sender=sender)
            if named:
                item["subagent"] = True  # its report back: the app draws it as this agent's hollow clone
            return [item]
        # A background command finishing (`Task id "..."`) is handled below (mid-turn it stays a
        # hidden note; after a finished agent reply it is promoted to a task wake in load_db).
        is_task = body.startswith('Task id "')
        if not is_task and title and ("Cron" in title or title.startswith("cron") or "Timer has expired" in title):
            # one of the agent's own `schedule` timers or crons fired: the turn it starts says so, nothing more
            return [dict(base, id="s%d" % idx, kind="wake", text="", source="timer")]
        if title:
            return [dict(base, id="s%d" % idx, kind="note", text=title)]
        return []
    if kind == 17:  # the run stopped on an error
        err = m.msg(24, 3)
        return [dict(base, id="s%d" % idx, kind="error", text=err.str(2) or err.str(1) or "出错")]
    return []


DB_BUSY_TIMEOUT = 2.0


def _is_db_busy(err):
    msg = str(err).lower()
    return "locked" in msg or "busy" in msg


def armed_schedules(items, since, at, ended=False):
    """The crons and one-shot timers a conversation set with agy's `schedule` since `since` (when its agy process
    started) that are still armed at `at`: [(args, seconds left or None for a cron)]. The model's turn goes on at
    once while the step stays running: the schedule is a background task inside agy, so a restart of agy ends every
    one of them, and agy only tells the agent ("stopped due to server restart") when it next speaks. A step left
    running by an agy that died before `since` is not armed any more. `ended`: agy has just stopped, and on its way
    out it marked every armed step done; take those too (one the agent cancelled itself is among them, so the
    notice says to skip it)."""
    out, seen = [], set()
    for it in reversed(items):
        if (it.get("ts") or 0) < since:
            break
        tool = it.get("tool") or {}
        if it.get("kind") != "tool" or tool.get("name") != "schedule" or \
                tool.get("status") not in (("running", "done") if ended else ("running",)):
            continue
        args = tool.get("args") or ""
        if args in seen:
            continue
        seen.add(args)
        if '"CronExpression"' in args:
            out.append((args, None))
            continue
        m = re.search(r'"DurationSeconds":\s*"?(\d+)', args)
        left = (it.get("ts") or 0) + int(m.group(1)) - at if m else 0
        if left > 0:
            out.append((args, left))
    return out[::-1]


def process_footprint(pid):
    """Bytes a process holds, counting what was compressed or swapped out (0 when unknown)."""
    try:
        if sys.platform == "darwin":
            out = subprocess.run(["footprint", "-p", str(pid)], capture_output=True, text=True, timeout=20).stdout
            m = re.search(r"phys_footprint:\s*([\d.]+)\s*([KMG]B)", out)
            return int(float(m.group(1)) * {"KB": 1 << 10, "MB": 1 << 20, "GB": 1 << 30}[m.group(2)]) if m else 0
        with open("/proc/%d/status" % pid) as f:
            kb = {k: int(v.split()[0]) for k, v in (line.split(":", 1) for line in f) if k in ("VmRSS", "VmSwap")}
        return sum(kb.values()) << 10
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0


def claude_cron_armed(items):
    """Claude Code's CronCreate jobs live in its process: one created and not deleted keeps it."""
    jobs = set()
    for it in items or []:
        tool = (it.get("tool") or {}) if it.get("kind") == "tool" else {}
        name = tool.get("name") or ""
        if name == "CronCreate" and tool.get("status") != "failed":
            jobs.add(it.get("id"))
        elif name == "CronDelete":
            jobs.clear()
    return bool(jobs)


def alarm_due(item):
    """When an unfinished schedule step fires: inf for a repeating one, 0 for one already overdue by
    minutes (agy left it unfinished, it will not fire any more). The shown args may be clipped, so
    read the two keys straight from the text."""
    args = (item.get("tool") or {}).get("args") or ""
    if '"CronExpression"' in args:
        return float("inf")
    m = re.search(r'"DurationSeconds":\s*(\d+)', args)
    due = (item.get("ts") or 0) + int(m.group(1)) if m else 0
    return due if due + 120 > now() else 0


def _with_db(path, fn):
    """Run fn(connection) on a conversation file, read only. Returns (result, used_immutable).

    Lock/busy errors are never retried with immutable=1 (which would skip -wal and hide recent writes).
    Only non-busy errors (e.g. an unrecovered -wal after a crash on a readonly file) fall back to
    immutable=1 so old conversations remain readable."""
    try:
        con = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=DB_BUSY_TIMEOUT)
        try:
            con.execute("pragma busy_timeout=%d" % int(DB_BUSY_TIMEOUT * 1000))
            return fn(con), False
        finally:
            con.close()
    except sqlite3.Error as e:
        if _is_db_busy(e):
            raise
        first = e
    try:
        con = sqlite3.connect("file:%s?mode=ro&immutable=1" % path, uri=True, timeout=DB_BUSY_TIMEOUT)
        try:
            return fn(con), True
        finally:
            con.close()
    except sqlite3.Error:
        raise first


PLUGINS_DIR = os.path.join(HOME, ".gemini", "config", "plugins")

REPO_AGENTIX_MCP = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))),
    "plugins", "agentix", ".mcp.json",
)


def claude_mcp_servers():
    """Direct HTTP MCP server for the Agentix board, passed per session to Claude Code.
    Claude Code suppresses plugin MCP servers when a claude.ai connector shares the same URL,
    routing calls through Anthropic's proxy (keyed by that account's connector id, which 404s
    after switching accounts). A session-level server overrides the connector so board calls
    always go straight to agentix.example.com regardless of which claude.ai account is signed in."""
    for path in (os.path.join(PLUGINS_DIR, "agentix", "mcp_config.json"), REPO_AGENTIX_MCP):
        try:
            with open(path) as f:
                servers = json.load(f).get("mcpServers") or {}
        except (OSError, ValueError):
            continue
        cfg = servers.get("agentix")
        if isinstance(cfg, dict) and cfg.get("url"):
            return [{"type": "http", "name": "agentix", "url": cfg["url"], "headers": []}]
    return []


def with_db(path, fn):
    """Run fn(connection) on a conversation file, read only."""
    res, _ = _with_db(path, fn)
    return res


def _file_stamp(path):
    try:
        st = os.stat(path)
        return (st.st_mtime, st.st_size)
    except OSError:
        return None


def _atomic_write_json(path, obj, trailing_newline=False, **dump_kwargs):
    folder = os.path.dirname(path) or "."
    os.makedirs(folder, exist_ok=True)
    tmp = "%s.%d.%s.tmp" % (path, os.getpid(), uuid.uuid4().hex[:8])
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, **dump_kwargs)
            if trailing_newline:
                f.write("\n")
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def cleanup_uploads(root=None, max_age=UPLOADS_MAX_AGE):
    """Remove uploaded attachment files older than max_age seconds and prune empty session dirs."""
    base = UPLOADS if root is None else root
    cutoff = now() - max_age
    removed = 0
    try:
        entries = list(os.scandir(base))
    except OSError:
        return 0
    for entry in entries:
        try:
            if entry.is_dir(follow_symlinks=False):
                empty = True
                for sub in os.scandir(entry.path):
                    try:
                        if sub.is_file(follow_symlinks=False) and sub.stat(follow_symlinks=False).st_mtime < cutoff:
                            os.unlink(sub.path)
                            removed += 1
                        else:
                            empty = False
                    except OSError:
                        empty = False
                if empty:
                    try:
                        os.rmdir(entry.path)
                    except OSError:
                        pass
            elif entry.is_file(follow_symlinks=False) and entry.stat(follow_symlinks=False).st_mtime < cutoff:
                os.unlink(entry.path)
                removed += 1
        except OSError:
            pass
    return removed


def read_annotation(path):
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return {}
    out = {}
    m = re.search(r'(?<![a-z_])title:\s*"((?:[^"\\]|\\.)*)"', text)
    if m:
        try:
            out["title"] = json.loads('"%s"' % m.group(1))
        except ValueError:
            out["title"] = m.group(1)
    out["archived"] = bool(re.search(r"(?<![a-z_])archived:\s*true", text))
    out["pinned"] = bool(re.search(r"(?<![a-z_])pinned:\s*true", text))
    return out


# --- Conversations --------------------------------------------------------------------------


def short(value, n=160):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


def text_of(content):
    if isinstance(content, dict):
        return content.get("text") or ""
    if isinstance(content, list):
        return "".join(text_of(c) for c in content)
    return ""


RECOMMENDED = re.compile(r"^\s*\(recommended\)\s*", re.I)


def choices_of(schema):
    out = []
    for o in schema.get("oneOf") or schema.get("anyOf") or []:
        if isinstance(o, dict) and "const" in o:
            out.append((str(o["const"]), str(o.get("title") or o["const"])))
    if not out:
        out = [(str(v), str(v)) for v in schema.get("enum") or []]
    return [dict({"id": cid, "name": RECOMMENDED.sub("", name)}, **({"recommended": True} if RECOMMENDED.match(name) else {}))
            for cid, name in out]


def form_questions(schema):
    """An elicitation's JSON schema as the app's questions, in order.

    agy's ask_question sends q<n> (oneOf: one answer, array of anyOf: several) and q<n>_other
    (optional free text); Claude Code's AskUserQuestion (through claude-agent-acp) the same shape as
    question_<n> and question_<n>_custom, with the short header as title and the question as
    description; other schemas get one question per field."""
    props = schema.get("properties") or {}
    out = []
    for key, prop in props.items():
        if not isinstance(prop, dict):
            continue
        if (key.endswith("_other") and key[:-6] in props) or (key.endswith("_custom") and key[:-7] in props):
            continue
        multi = prop.get("type") == "array"
        options = choices_of(prop.get("items") or {} if multi else prop)
        other = next((key + x for x in ("_other", "_custom") if key + x in props), None)
        title = (prop.get("description") or prop.get("title") if key.startswith("question_")
                 else prop.get("title") or prop.get("description"))
        out.append({"key": key, "title": title or key, "multi": multi, "options": options, "other": other})
    return out


def _is_refusal_fallback_question(question):
    """Whether a pending question is Claude Code's refusal-fallback consent form."""
    qs = (question or {}).get("questions") or []
    if len(qs) != 1 or qs[0].get("key") != "choice" or qs[0].get("other"):
        return False
    ids = {o.get("id") for o in (qs[0].get("options") or [])}
    return "retry_fallback" in ids and "cancelled" in ids


def _question_text_answer(question, text):
    """Return an `answers` dict if a typed chat message can answer this form, or None to decline and send normally."""
    qs = (question or {}).get("questions") or []
    if not qs:
        return None
    first = qs[0]
    if first.get("other"):
        return {first["other"]: text}
    options = first.get("options") or []
    if not options:
        return {first["key"]: text}
    needle = text.strip().lower()
    if needle:
        for opt in options:
            oid = str(opt.get("id") or "")
            name = str(opt.get("name") or "")
            if needle in (oid.strip().lower(), name.strip().lower()):
                return {first["key"]: [oid] if first.get("multi") else oid}
    return None


def resolve_model_id(raw, models=None):
    """Normalize a model id or display name to a canonical model id when known."""
    if not isinstance(raw, str):
        return None
    val = raw.strip()
    if not val:
        return None
    pool = models or STORE.models or []
    low = val.lower()
    for m in pool:
        mid = (m.get("id") or "").strip()
        if mid and mid.lower() == low:
            return mid
    for m in pool:
        mid = (m.get("id") or "").strip()
        name = (m.get("name") or "").strip()
        if mid and name and name.lower() == low:
            return mid
    return val


def _member_raw_model(entry):
    if not isinstance(entry, dict):
        return None
    return entry.get("model") or None


_NO_REPLY_LINE_RE = re.compile(r"^[ \t]*[*_`]*NO_REPLY(?:[*_`]*[ \t.。!！]*$|(?=[A-Z]))")
_NO_REPLY_TAIL_PREFIX_RE = re.compile(r"^[ \t]*[*_`]*([A-Z_]+)$")
_FENCE_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})")


def is_no_reply(text):
    """Turn ending that starts with NO_REPLY (allowing leading whitespace, backticks or emphasis)."""
    return isinstance(text, str) and text.lstrip(" \t\r\n`*_").startswith("NO_REPLY")


NO_REPLY_FAKE = re.compile(r"<USER_REQUEST>|<ADDITIONAL_METADATA>|New posts for you on the board")


def no_reply_runaway(text):
    """A NO_REPLY the model wrote on past (app-bugs#167): on a long context Antigravity sometimes misses the end of
    the turn after it and goes on inventing board input (`NO_REPLYCP\n<USER_REQUEST>\nNew posts for you…`), up to
    262K tokens. Forged input markers, a word glued on and going on, or more than 48 characters of anything else."""
    if not is_no_reply(text):
        return False
    rest = text.lstrip(" \t\r\n`*_")[len("NO_REPLY"):]
    if NO_REPLY_FAKE.search(rest):
        return True
    if rest[:1].isalnum() and ("\n" in rest or len(rest) > 8):
        return True
    return len(re.sub(r"[\W_]+", "", rest)) > 48


def strip_no_reply_lines(text, live=False):
    """Strip stray standalone NO_REPLY lines from assistant text (outside fenced code blocks).
    Pure/prefix NO_REPLY messages are preserved so silent-turn detection suppresses push/unread/sort
    and the client folds the turn cleanly."""
    if not isinstance(text, str) or not text:
        return ""
    if is_no_reply(text):
        return "NO_REPLY" if no_reply_runaway(text) else text.strip()
    if "NO_REPLY" not in text and not live:
        return text.strip()
    lines = text.splitlines()
    out = []
    fence = None
    removed = False
    for i, line in enumerate(lines):
        fm = _FENCE_RE.match(line)
        if fm:
            mark = fm.group(1)
            if fence is None:
                fence = mark[0] * len(mark)
            elif line.lstrip().startswith(fence) and line.lstrip()[len(fence):].strip() == "":
                fence = None
            out.append(line)
            continue
        if fence is None:
            if _NO_REPLY_LINE_RE.match(line):
                removed = True
                continue
            if live and i == len(lines) - 1:
                pm = _NO_REPLY_TAIL_PREFIX_RE.match(line)
                if pm and "NO_REPLY".startswith(pm.group(1)):
                    removed = True
                    continue
        out.append(line)
    if not removed:
        return text.strip()
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def _drop_mid_turn_no_reply(items):
    """Drop standalone NO_REPLY agent items that appear before a later agent item in the same turn,
    keeping only a turn's final NO_REPLY so silent-turn suppression and client folding still work."""
    if not any(it.get("kind") == "agent" and is_no_reply(it.get("text")) for it in items):
        return items
    out = []
    turn = []

    def flush():
        if not turn:
            return
        last_agent_idx = -1
        for i in range(len(turn) - 1, -1, -1):
            if turn[i].get("kind") == "agent":
                last_agent_idx = i
                break
        for i, it in enumerate(turn):
            if i != last_agent_idx and it.get("kind") == "agent" and is_no_reply(it.get("text")):
                continue
            out.append(it)
        turn.clear()

    for it in items:
        if it.get("kind") in ("user", "inbox", "wake"):
            flush()
        turn.append(it)
    flush()
    return out


_BG_SHELL_WRAPPERS = frozenset(("nohup", "time"))
_BG_SKIP_SEGS = frozenset(("cd", "export", "unset", "set", "source", ".", "mkdir", "true", ":"))
_BG_CONTROL_KW = frozenset(("until", "while", "for", "if", "case", "{", "(", "[[", "["))
_BG_SSH_VAL_FLAGS = frozenset(("-b", "-c", "-D", "-E", "-e", "-F", "-I", "-i", "-J", "-L", "-l",
                               "-m", "-O", "-o", "-p", "-Q", "-R", "-S", "-W", "-w"))
_BG_TIMEOUT_VAL_FLAGS = frozenset(("-k", "--kill-after", "-s", "--signal"))
_BG_INTERPRETERS = frozenset(("python", "python3", "node", "ruby", "perl"))
_BG_SHELLS = frozenset(("bash", "sh", "zsh", "dash"))
_BG_MULTI_WORD_CMDS = frozenset(("iosdev", "uv", "npm", "pnpm", "yarn", "npx", "bun", "cargo",
                                 "go", "git", "gh", "docker", "wrangler", "xcodebuild", "pytest",
                                 "vitest", "swift", "make", "redeploy"))


def _shlex_tokens(text):
    """Tokenize a shell snippet preserving operators (&&, ;, |, >), or None on unbalanced quotes."""
    try:
        lex = shlex.shlex(text, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        return list(lex)
    except ValueError:
        return None


def _short_host(target):
    h = str(target or "").strip().rsplit("@", 1)[-1]
    if not h:
        return ""
    if h.count(".") >= 2 and len(h) > 24:
        return h.split(".", 1)[0]
    return h


def _first_meaningful_segment(tokens):
    """Split on top-level ';' / '&&' and pick the first non-boilerplate command segment."""
    segs = []
    cur = []
    for tok in tokens:
        if tok in (";", "&&"):
            if cur:
                segs.append(cur)
                cur = []
        else:
            cur.append(tok)
    if cur:
        segs.append(cur)
    if not segs:
        return []
    for i, seg in enumerate(segs):
        j = 0
        while j < len(seg) and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", seg[j]):
            j += 1
        head = seg[j] if j < len(seg) else ""
        if head in _BG_SKIP_SEGS:
            continue
        if head == "sleep" and i + 1 < len(segs):
            continue
        return seg[j:]
    return segs[-1]


def _trim_pipeline_and_redirs(tokens):
    """Keep the primary command before pipes, redirections, or backgrounding."""
    out = []
    for i, tok in enumerate(tokens):
        if tok in ("|", "||", "&", ">", ">>", "<", "<<", "&>", ">&"):
            break
        if tok.isdigit() and i + 1 < len(tokens) and tokens[i + 1] in (">", ">>", "<", ">&"):
            break
        if re.match(r"^\d*[<>]", tok):
            break
        out.append(tok)
    return out


def _command_bg_title(command):
    """Readable short label for a background shell command when the tool call omitted description."""
    raw = " ".join(str(command or "").split()).strip()
    if not raw:
        return "background task"
    host = ""
    cur = raw
    for _ in range(6):
        tokens = _shlex_tokens(cur)
        if not tokens:
            break
        seg = _trim_pipeline_and_redirs(_first_meaningful_segment(tokens))
        if not seg:
            break
        i = 0
        unwrapped = False
        while i < len(seg):
            tok = seg[i]
            if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tok):
                i += 1
                continue
            base = os.path.basename(tok)
            if base in _BG_SHELL_WRAPPERS:
                i += 1
                continue
            if base == "env":
                i += 1
                while i < len(seg):
                    if seg[i] in ("-u", "-C", "-S") and i + 1 < len(seg):
                        i += 2
                    elif seg[i].startswith("-") or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", seg[i]):
                        i += 1
                    else:
                        break
                continue
            if base in ("timeout", "gtimeout"):
                i += 1
                while i < len(seg) and seg[i].startswith("-"):
                    flag = seg[i]
                    i += 2 if flag in _BG_TIMEOUT_VAL_FLAGS and i + 1 < len(seg) else 1
                if i < len(seg) and re.match(r"^\d+(?:\.\d+)?[smhd]?$", seg[i]):
                    i += 1
                continue
            if base in ("nice", "caffeinate", "sudo", "stdbuf", "arch"):
                i += 1
                while i < len(seg) and seg[i].startswith("-"):
                    i += 2 if seg[i] in ("-n", "-t", "-u", "-o", "-e", "-i") and i + 1 < len(seg) else 1
                continue
            if base == "ssh":
                i += 1
                while i < len(seg) and seg[i].startswith("-"):
                    flag = seg[i]
                    if flag in _BG_SSH_VAL_FLAGS and i + 1 < len(seg):
                        i += 2
                    else:
                        i += 1
                if i < len(seg):
                    host = host or _short_host(seg[i])
                    i += 1
                if i < len(seg):
                    cur = " ".join(seg[i:]) if len(seg[i:]) > 1 else seg[i]
                    unwrapped = True
                else:
                    return clip("ssh " + host, 60) if host else "ssh"
                break
            if base in _BG_SHELLS and i + 2 < len(seg) and re.fullmatch(r"-[a-zA-Z]*c[a-zA-Z]*", seg[i + 1]):
                cur = seg[i + 2]
                unwrapped = True
                break
            break
        if unwrapped:
            continue
        seg = seg[i:]
        if not seg:
            break
        head = seg[0]
        if head in _BG_CONTROL_KW:
            return clip("command on " + host, 60) if host else "background command"
        base = os.path.basename(head)
        rest = seg[1:]
        label = ""
        if base == "remote-sim.sh":
            for j, a in enumerate(rest):
                if a == "--uitest-file" and j + 1 < len(rest):
                    stem = os.path.splitext(os.path.basename(rest[j + 1]))[0]
                    if stem:
                        label = stem
                        break
            if not label:
                label = base
        elif base in _BG_INTERPRETERS or re.fullmatch(r"python3(?:\.\d+)?", base):
            prog = "python3" if base.startswith("python3") else base
            if "-c" in rest or "-e" in rest:
                label = prog + " script"
            else:
                mod = ""
                for j, a in enumerate(rest):
                    if a == "-m" and j + 1 < len(rest):
                        mod = rest[j + 1]
                        target = next((os.path.basename(x).split(".", 1)[0] for x in rest[j + 2:] if not x.startswith("-")), "")
                        label = (mod + (" " + target if target else "")) if mod in ("unittest", "pytest") else ("%s -m %s" % (prog, mod))
                        break
                if not label:
                    script = next((x for x in rest if not x.startswith("-")), "")
                    label = ("%s %s" % (prog, os.path.basename(script))) if script else prog
        elif base in _BG_SHELLS:
            script = next((x for x in rest if not x.startswith("-")), "")
            label = os.path.basename(script) if script else base
        elif base in _BG_MULTI_WORD_CMDS:
            picked = [base]
            skip_next = False
            for a in rest:
                if skip_next:
                    skip_next = False
                    continue
                if a.startswith("-"):
                    if a in ("-C", "-f", "-o", "--ref", "--device", "--scheme", "--destination", "-p"):
                        skip_next = True
                    continue
                if "$" in a or len(a) > 36:
                    continue
                picked.append(os.path.basename(a) if "/" in a else a)
                if len(picked) >= 3:
                    break
            label = " ".join(picked)
        else:
            arg = next((x for x in rest if not x.startswith("-") and "$" not in x and len(x) <= 32), "")
            if arg and "/" in arg:
                arg = os.path.basename(arg)
            label = ("%s %s" % (base, arg)).strip() if arg else base
        if host and host not in label:
            label = "%s on %s" % (label, host)
        return clip(label, 60)
    return clip("command on " + host, 60) if host else (tools.cmd(raw, 60) or "background command")


def _tool_bg_title(tool):
    """Short human-readable label for a background task, preferring its tool description."""
    if not isinstance(tool, dict):
        return "background task"
    desc = " ".join(str(tool.get("desc") or "").split()).strip()
    if desc:
        return clip(desc, 60)
    if tool.get("command"):
        return _command_bg_title(tool.get("command"))
    for key in ("summary", "done", "doing"):
        val = " ".join(str(tool.get(key) or "").split()).strip()
        if val:
            return clip(val, 60)
    return "background task"


def retried_errors(steps):
    """Error steps (kind=17) the run got past. agy writes one for every failed model call and then retries,
    several times in a row when the upstream keeps failing ("API error (attempt 1): ... EOF", attempt 2, ...).
    Only an error the run stopped on is worth showing: any model response (kind=15, a silent NO_REPLY one
    too) later in the same turn means it did not. A turn starts with new input: the user's message (14) or
    something delivered to the agent (101), such as a timer whose turn failed on its own."""
    retried, pending = set(), []
    for idx in sorted(steps):
        kind = steps[idx][0][0]
        if kind == 17:
            pending.append(idx)
        elif kind == 15:
            retried.update(pending)
            pending.clear()
        elif kind in (14, 101):
            pending.clear()
    return retried


def silent_turn_steps(steps):
    """Step indices belonging to turns whose final finished agent reply is NO_REPLY.
    Such turns stay visible in the transcript for now, but send no push, mark nothing unread,
    and do not bump sidebar ordering; unretried errors (kind=17) still notify."""
    silent = set()
    turn = []

    def flush():
        if not turn:
            return
        last_agent = None
        for _, kind, status, items in reversed(turn):
            if kind == 15 and status in DONE:
                it = next(
                    (i for i in reversed(items) if i.get("kind") == "agent" and (i.get("text") or "").strip()),
                    None,
                )
                if it is not None:
                    last_agent = it
                    break
        if last_agent is not None and is_no_reply(last_agent.get("text")):
            silent.update(idx for idx, _, _, _ in turn)
        turn.clear()

    for idx in sorted(steps):
        (kind, status, _), items = steps[idx]
        if kind == 14:
            flush()
        turn.append((idx, kind, status, items))
    flush()
    return silent


class Session:
    def __init__(self, sid, source):
        self.id = sid
        self.source = source  # "cli": the runner can drive it; "app": Antigravity's own, read only
        self.meta = {}  # title, archived, pinned, cwd, parent, agent, steps
        self.cwd = None
        self.steps = {}  # idx -> ((type, status, size), [items])
        self.step_times = {}  # idx -> max(created_ts, completed_ts)
        self.retried_steps = set()
        self.db_items = []
        self.db_stamp = None
        self.updated = 0.0
        self.planner_done = -1  # index of the newest finished model response
        self.open_planner = set()
        self.db_slim_snap = {}
        self.tail_group = 0
        self.user_steps = 0
        # agy's own time to first token of the first model call after each of your messages, by the
        # message's step: put on the message's item, for the live card's header.
        self.ttft = {}  # message step -> {"ttft", "pendingSecs", "prepSecs"}
        self.ttft_asked = set()
        self.last_send = 0.0  # when the runner last took a message from you for this conversation
        self.stopped_at = 0.0  # when Stop was last pressed for this conversation
        self.last_start = None  # {"at", "secs", "kind"}: the last wait for agy to start or load this conversation
        self._seen_user_step = 0
        self._prev_turn = False
        self._turn_dropped_at = 0.0
        self.last_step = None  # (type, status, tool name)
        self.running = False  # a recent step is unfinished
        self.alarm_due = 0  # when the latest armed schedule fires (inf for a repeating one)
        self._bg_cleared_at = 0.0  # background tasks started at or before this died with their host/reload
        self.tail = []  # text streaming in over ACP that the file does not hold yet
        self.tail_open = False
        self.pending = []  # messages sent from here that the file does not hold yet
        self.sent = {}  # item id -> what was sent
        self.loaded_in = None  # (account, folder) of the agy process that has it loaded (see `loaded`)
        self.loading = False
        self.loaded_at = 0.0  # monotonic timestamp when session/load completed
        self.replay_until = 0.0  # monotonic deadline to suppress async session/load history replay
        self.replay_confirmed = False  # True once a post-load user_message_chunk confirms history replay
        self.turn = False  # a prompt we sent is running
        self.inflight = 0  # our session/prompt calls agy has not answered yet
        self.stream = None  # timing of the running prompt, for telemetry
        self.queue = []
        self.models = None
        self._model = None  # see `model`
        self.question = None
        self.snapshot = {}  # slim item id -> serialized, as last sent to clients
        self.last_live_flush = 0.0
        self.state_sent = None
        self.models_sent = None
        self._last_working = False
        self.dirty = True

    @property
    def mine(self):
        return STORE.org["sessions"].get(self.id) or {}

    @property
    def model(self):
        """The model the engine reported or was told. Kept in organize.json too: the engine only reports it when the
        conversation is loaded, so after a runner restart an untouched conversation would otherwise have none."""
        return self._model

    @model.setter
    def model(self, value):
        self._model = value
        if value and self.mine.get("model") != value:
            with STORE.lock:
                STORE.org["sessions"].setdefault(self.id, {})["model"] = value
                with contextlib.suppress(OSError):
                    STORE.save_org()

    @property
    def archived(self):
        return bool(self.mine.get("archived", self.meta.get("archived")))

    @property
    def db_path(self):
        return os.path.join(DIRS[self.source], "conversations", self.id + ".db")

    # reading the file ----------------------------------------------------------------------

    def read_db(self):
        """Re-read the steps that changed. Returns True when anything did. The caller holds STORE.lock."""
        return self.apply_db(self.load_db())

    def load_db(self):
        """The slow half of read_db, run without STORE.lock: stat the file, fetch the steps that changed
        and parse them into what the session will hold. Returns a plan for apply_db, or None when there is
        nothing to take. Parsing every conversation under the lock at startup held up every request for
        about 12 seconds after each runner restart."""
        path = self.db_path
        base_stamp, base_steps = self.db_stamp, self.steps
        stamp, changed = [], 0.0
        for p in (path, path + "-wal"):
            try:
                st = os.stat(p)
                stamp.append((st.st_mtime, st.st_size))
                if st.st_size:  # readers leave an empty -wal behind, with their own time on it
                    changed = max(changed, st.st_mtime)
            except OSError:
                stamp.append(None)
        if stamp == base_stamp:
            return None
        plan = {"base": (base_stamp, base_steps), "stamp": stamp}
        if stamp[0] is None:
            plan["gone"] = bool(base_stamp is not None and base_stamp[0] is not None and (self.db_items or base_steps))
            return plan

        def read(con):
            heads = con.execute("select idx, step_type, status, length(step_payload) from steps order by idx").fetchall()
            want = [h[0] for h in heads if (base_steps.get(h[0]) or (None,))[0] != tuple(h[1:])]
            rows = {}
            for i in range(0, len(want), 200):
                part = want[i:i + 200]
                q = "select idx, step_payload from steps where idx in (%s)" % ",".join("?" * len(part))
                rows.update(con.execute(q, part).fetchall())
            return heads, rows

        try:
            (heads, rows), used_immutable = _with_db(path, read)
        except sqlite3.Error:
            return None  # mid-write or not a conversation yet: try again on the next pass
        had_steps = bool(base_steps)
        if used_immutable and had_steps:
            head_ids = {h[0] for h in heads}
            if set(base_steps) - head_ids:
                return None  # never let immutable=1 (which skips -wal) erase already-read steps
            for idx, kind, status, size in heads:
                prev = base_steps.get(idx)
                if prev and ((prev[0][1] in DONE and status not in DONE) or size < prev[0][2]):
                    return None
        first_read = base_stamp is None
        steps, step_times = dict(base_steps), dict(self.step_times)
        for idx, kind, status, size in heads:
            if idx not in rows:
                continue
            payload = rows[idx] or b""
            if kind == 17 and idx not in base_steps and not first_read:
                TELEMETRY.record("run_error", session=self.id, step=idx,
                                 interrupted=b"stream was interrupted" in payload,
                                 text=b" ".join(re.findall(rb"[\x20-\x7e]{12,}", payload)[:3]).decode("ascii", "replace")[:300])
            m = Msg(payload)
            step_times[idx] = max(m.int(5, 1, 1), m.int(5, 8, 1))
            try:
                items = step_items(idx, kind, status, m, sid=self.id)
            except Exception:
                items = []
            steps[idx] = ((kind, status, size), items)
        if not used_immutable:
            for idx in set(steps) - {h[0] for h in heads}:
                del steps[idx]
                step_times.pop(idx, None)
        order = sorted(steps)
        retried = retried_errors(steps)
        # An agy background command finishing after the agent ended its turn (previous step was an
        # agent reply) woke the new turn: show it as a task wake (terminal icon), not a hidden note.
        task_wakes = {
            b for a, b in zip(order, order[1:])
            if steps[b][0][0] == 101
            and len(steps[b][1]) == 1 and steps[b][1][0].get("kind") == "note"
            and str(steps[b][1][0].get("text") or "").endswith(" finished")
            and steps[a][0][0] == 15 and any(it.get("kind") == "agent" for it in steps[a][1])
        }
        db_items = [
            (dict({k: it[k] for k in ("id", "ts", "ord") if k in it}, kind="wake", text="", source="task")
             if idx in task_wakes else it)
            for idx in order if idx not in retried for it in steps[idx][1]
        ]
        fresh = {it["id"] for idx in rows if idx in steps for it in steps[idx][1]}
        for it in db_items:  # a sender given by conversation id reads better by name
            other = STORE.sessions.get(it.get("sender") or "")
            if other:
                it["sender"] = other.title
                fresh.add(it["id"])
        # Only the steps just read changed: serializing all of a long conversation's items again on
        # every write (thousands of them, several times a second while it runs) held up everything else.
        old_snap = self.db_slim_snap
        slim_snap = {it["id"]: (old_snap.get(it["id"]) if it["id"] not in fresh else None)
                     or json.dumps(slim_item(it), ensure_ascii=False, sort_keys=True) for it in db_items}

        def tool_name(idx):
            its = steps[idx][1]
            return its[0]["tool"]["name"] if its and its[0]["kind"] == "tool" else None

        plan.update(
            heads=heads, rows=rows, steps=steps, step_times=step_times, retried=retried, db_items=db_items,
            slim_snap=slim_snap, keep_stamp=bool(used_immutable and had_steps and stamp[1] and stamp[1][1]),
            updated=max(self.updated, changed) if used_immutable else changed,
            # The newest finished model response, by step index: a count would go down when agy clears old
            # steps, leaving a streamed tail that waits for it to grow on screen for good.
            planner_done=max((h[0] for h in heads if h[1] == 15 and h[2] in DONE), default=-1),
            open_planner={"s%d" % h[0] for h in heads if h[1] == 15 and h[2] not in DONE},
            user_steps=sum(1 for h in heads if h[1] == 14),
            last_step=(heads[-1][1], heads[-1][2], tool_name(heads[-1][0])) if heads else None,
            # A command can still be running behind a finished model turn, so look a few steps back.
            running=any(h[2] not in DONE and tool_name(h[0]) not in QUIET_TOOLS for h in heads[-12:]),
            alarm_due=max((alarm_due(steps[h[0]][1][0]) for h in heads
                           if h[2] not in DONE and tool_name(h[0]) == "schedule"), default=0),
        )
        return plan

    def apply_db(self, plan):
        """Take what load_db read, under STORE.lock. Returns True when anything changed. A plan made
        before another read was taken is dropped: that read is as new or newer."""
        if plan is None or self.db_stamp != plan["base"][0] or self.steps is not plan["base"][1]:
            return False
        if "gone" in plan:
            self.db_stamp = plan["stamp"]
            if not plan["gone"]:
                return False
            self.steps = {}
            self.step_times = {}
            self.retried_steps = set()
            self.db_items = []
            self.db_slim_snap = {}
            self.last_step = None
            self.running = False
            self.dirty = True
            return True
        if not plan["keep_stamp"]:
            self.db_stamp = plan["stamp"]
        self.updated = plan["updated"]
        self.steps, self.step_times = plan["steps"], plan["step_times"]
        self.retried_steps = plan["retried"]
        self.db_items = plan["db_items"]
        self.db_slim_snap = plan["slim_snap"]
        for idx, out in self.ttft.items():  # agy's first-token times, which may have come in while this was read
            for it in (self.steps.get(idx) or (None, []))[1]:
                if any(it.get(k) != v for k, v in out.items()):
                    it.update(out)
                    self.db_slim_snap[it["id"]] = json.dumps(slim_item(it), ensure_ascii=False, sort_keys=True)
        for k in ("planner_done", "open_planner", "user_steps", "last_step", "running", "alarm_due"):
            setattr(self, k, plan[k])
        self._want_ttft(plan["heads"])
        self.dirty = True
        return True

    def _want_ttft(self, heads):
        """Once the first model call after your newest message has finished, ask agy how long it
        took to its first token (it only reports a call once the call is over)."""
        user = next((h[0] for h in reversed(heads) if h[1] == 14), None)
        if user is None or user in self.ttft or user in self.ttft_asked:
            return
        # Only a message just sent, to a conversation agy has loaded: the live card is gone for older
        # ones, and reading every conversation at startup would ask agy about all of them.
        if not self.loaded or now() - (self.step_times.get(user) or 0) > 600:
            return
        reply = next((h for h in heads if h[0] > user and h[1] == 15), None)
        if not reply or reply[2] not in DONE:
            return
        self.ttft_asked.add(user)
        threading.Thread(target=self._fetch_ttft, args=(user, reply[0]), daemon=True).start()

    def _fetch_ttft(self, user, reply):
        """Where the wait before the first token went, from agy's own times: pending (the runner took
        the message until agy recorded it), preparing (until agy made the model call: loading, hooks,
        system messages) and the call's time to first token."""
        try:
            calls = language_server("GetCascadeTrajectoryGeneratorMetadata", {"cascadeId": self.id}, sid=self.id,
                                    timeout=40).get("generatorMetadata") or []
            steps = language_server("GetCascadeTrajectorySteps", {"cascadeId": self.id}, sid=self.id,
                                    timeout=40).get("steps") or []
        except Exception as e:
            log("ttft failed", self.id, e)
            return
        call = next((c for c in calls if reply in [int(i) for i in c.get("stepIndices") or []]), None)
        ttft = (call or {}).get("chatModel", {}).get("timeToFirstToken")
        if not ttft:
            return

        def created(i):
            return stamp_of(((steps[i] if i < len(steps) else {}).get("metadata") or {}).get("createdAt"))

        out = {"ttft": round(seconds(ttft), 3)}
        took, asked = created(user), created(reply)
        if took and 0 < took - self.last_send < 3600:
            out["pendingSecs"] = round(took - self.last_send, 3)
        if took and asked and asked >= took:
            out["prepSecs"] = round(asked - took, 3)
        st = self.last_start
        if st and st["at"] >= self.last_send - 1 and (not took or st["at"] <= took):
            out["startSecs"], out["startKind"] = st["secs"], st["kind"]
        TELEMETRY.record("ttft", session=self.id, step=reply, ms=out["ttft"] * 1000,
                         pending=out.get("pendingSecs"), prep=out.get("prepSecs"))
        with STORE.lock:
            self.ttft[user] = out
            for it in (self.steps.get(user) or (None, []))[1]:
                it.update(out)
                self.db_slim_snap[it["id"]] = json.dumps(slim_item(it), ensure_ascii=False, sort_keys=True)
            self.dirty = True
        STORE.wake()

    def full_item(self, item_id):
        m = re.match(r"s(\d+)", item_id)
        if not m:
            return None
        try:
            row = with_db(self.db_path, lambda con: con.execute(
                "select idx, step_type, status, step_payload from steps where idx=?", (int(m.group(1)),)).fetchone())
        except sqlite3.Error:
            return None
        if not row:
            return None
        return next((it for it in step_items(row[0], row[1], row[2], row[3] or b"", full=True, sid=self.id) if it["id"] == item_id), None)

    def media_bytes(self, step_idx, media_idx, thumb=False):
        """Return (bytes, mime) for one media entry inside a kind=14 user step."""
        try:
            row = with_db(self.db_path, lambda con: con.execute(
                "select step_payload from steps where idx=? and step_type=14", (step_idx,)).fetchone())
        except sqlite3.Error:
            row = None
        if not row:
            raise KeyError("step")
        medias = Msg(row[0] or b"").msg(19).msgs(9)
        if media_idx < 0 or media_idx >= len(medias):
            raise KeyError("media")
        mm = medias[media_idx]
        declared_mime = mm.str(1).strip()
        raw_thumb = mm.raw(6)
        thumb_bytes = bytes(raw_thumb) if isinstance(raw_thumb, (bytes, bytearray)) else b""
        raw_inline = mm.raw(2)
        inline_bytes = bytes(raw_inline) if isinstance(raw_inline, (bytes, bytearray)) else b""
        disk_path = mm.str(5).strip()
        if thumb and thumb_bytes:
            return thumb_bytes, sniff_mime(thumb_bytes, declared_mime or "application/octet-stream")
        if disk_path:
            allowed_root = os.path.join(DIRS[self.source], "brain", self.id, ".user_uploaded")
            safe_path = within_dir(allowed_root, disk_path)
            if safe_path and os.path.isfile(safe_path):
                try:
                    with open(safe_path, "rb") as f:
                        data = f.read()
                    return data, declared_mime or sniff_mime(data)
                except OSError:
                    pass
        if inline_bytes:
            return inline_bytes, declared_mime or sniff_mime(inline_bytes)
        if thumb_bytes:
            return thumb_bytes, sniff_mime(thumb_bytes, declared_mime or "application/octet-stream")
        raise KeyError("media")

    # the transcript ------------------------------------------------------------------------

    def items(self):
        self.tail = [t for t in self.tail if self.planner_done <= t["base"]
                     and (self.turn or now() - t["ts"] < 8)]
        in_q = {id(q) for q in self.queue}
        # A message sent before a runner restart lost its `turn` with the old process: it stays while the agent is
        # still at work, since agy takes a steer in only at its next step.
        def _keep_pending(p):
            if p.get("queued") or id(p) in in_q:
                return True
            if p.get("kind") == "error":
                if self.user_steps > p["base"]:
                    return False
                pb = p.get("planner_base")
                if pb is not None and self.planner_done > pb:
                    return False
                return True
            return self.user_steps <= p["base"] and (
                self.turn or now() - p["ts"] < 30 or (p.get("restored") and self.working)
            )

        self.pending = [p for p in self.pending if _keep_pending(p)]
        out = self.db_items
        if self.tail and self.open_planner:
            # The file already holds the unfinished turn the tail is streaming: show the tail only.
            out = [it for it in out if it["kind"] not in ("thought", "agent") or it["id"][:-1] not in self.open_planner]
        else:
            out = list(out)
        strip = ("base", "planner_base", "group", "steer", "restored")
        # A board agent's wake, sent from here, is the posts it brings as messages from their senders straight away,
        # as its saved copy will be, never a moment as a message from the user.
        for p in self.pending:
            out += board_input({k: v for k, v in p.items() if k not in strip}, self.id)
        for t in self.tail:
            item = {k: v for k, v in t.items() if k not in strip}
            if t["kind"] == "agent":
                item["text"] = strip_no_reply_lines(strip_cli_hints(t["text"]), live=True)
            out.append(item)
        out = _drop_mid_turn_no_reply(out)
        # The text keeps the @id an agent wrote: the app resolves it when it draws (`SwarmMarkdown.mention`,
        # `AppModel.agentRuns`), so a mention always shows the agent's current mark, name and conversation.
        # Writing the conversation of the moment into the text instead froze a dead id into every older
        # message, and the agent's next engine left those as gray discs pointing at a retired conversation
        # (app-bugs#114, 2026-12-04).
        return out

    def _adopted_prompt_since(self):
        """Start timestamp of an in-flight session/prompt still running in a surviving agyhost, or None."""
        if self.source not in ("cli", "claude"):
            return None
        acp = self._host_acp()
        if not (acp and acp.alive()):
            return None
        active = getattr(acp, "active_prompts", None)
        if not isinstance(active, dict):
            return None
        val = active.get(self.id)
        return val if isinstance(val, (int, float)) else None

    @property
    def working(self):
        if self.turn:
            return True
        if self._adopted_prompt_since() is not None:
            return True
        if self.source in ("cli", "claude"):
            # Any RUNNING step or recent tool result recorded before the current host started (or after it exited)
            # died with the previous host and must not read as working for 2 hours.
            if self._host_dead_for_bg():
                return False
            cutoff = self._bg_cutoff()
            if cutoff and self.updated <= cutoff:
                return False
        if self.running and now() - self.updated < 2 * 3600:  # older than that, agy died under it
            return True
        if self.last_step and self.last_step[0] in (14, 101, 132) and self.last_step[1] == 3 \
                and self.last_step[2] not in QUIET_TOOLS and now() - self.updated < 90:
            # A message, a delivery or a tool result the model has not answered yet. Not once Stop was
            # pressed after the last message: a turn stopped before its first token ends on your message
            # (and the context agy adds after it, kind 101), and read as working for another 90 s
            # although agy had already stopped.
            return not self.stopped_at > self.last_send
        return False

    def _has_unqueued_user(self):
        in_q = {id(q) for q in self.queue}
        return any(p.get("kind") == "user" and not p.get("queued") and id(p) not in in_q and self.user_steps <= p.get("base", -1)
                   for p in self.pending)

    @property
    def waiting(self):
        """Inside its turn but parked in a wait (swarm_wait for mentions, a schedule): agy keeps the turn
        open for hours, yet nothing runs until a message comes. The app shows that as a finished turn."""
        ps = self._adopted_prompt_since()
        if ps is not None and ps > (self.updated or 0):
            return False
        return bool(self.last_step and self.last_step[2] in QUIET_TOOLS and not self.streaming
                    and not self._has_unqueued_user())

    @property
    def answered(self):
        """Nothing left to do: the last step is a finished reply and nothing has followed it for a while.
        A coordinator's turn stays open after its answer (for hours, until the next message), with no
        swarm_wait step to show for it. A command still running behind the reply is a background task
        (a foreground one would hold the reply back): the agent has answered all the same."""
        ps = self._adopted_prompt_since()
        if ps is not None and ps > (self.updated or 0):
            return False
        return bool(self.last_step and self.last_step[0] == 15 and self.last_step[1] in DONE
                    and not self.streaming and now() - self.updated >= ANSWERED_AFTER
                    and not self._has_unqueued_user())

    @property
    def streaming(self):
        """Text is streaming in right now. A reply that ends a coordinator's turn is followed by no tool
        call and, while its swarm runs, no end of the prompt either, so an open tail alone would keep it
        speaking (and the turn unanswered) until the next model call."""
        return bool(self.tail_open and self.tail and now() - self.tail[-1]["ts"] < STREAM_QUIET)

    @property
    def busy(self):
        """Working on something now: what the app, the sidebar and the member list call working."""
        return self.working and not self.waiting and not self.answered

    @property
    def next_wake(self):
        """Earliest upcoming scheduled wake-up (unix seconds), from board post(at) or agy schedule."""
        t = now()
        cands = []
        bw = STORE.board_wakes.get(self.id)
        if isinstance(bw, (int, float)) and bw > t:
            cands.append(float(bw))
        ad = self.alarm_due
        if isinstance(ad, (int, float)) and math.isfinite(ad) and ad > t:
            cands.append(float(ad))
        return min(cands) if cands else None

    @property
    def next_wake_title(self):
        """Human-readable intent of the earliest upcoming board post(at) wake, if any."""
        t = now()
        bw = STORE.board_wakes.get(self.id)
        if not isinstance(bw, (int, float)) or bw <= t:
            return None
        ad = self.alarm_due
        if isinstance(ad, (int, float)) and math.isfinite(ad) and ad > t and ad < bw:
            return None
        title = STORE.board_wake_titles.get(self.id)
        return str(title).strip() if title else None

    _AGY_BG_TOOLS = frozenset(("run_command", "run_workflow", "invoke_subagent"))

    def _host_acp(self):
        """The running ACP host that serves this conversation, if one exists (without starting one)."""
        if self.source == "claude":
            return CLAUDE.by_account.get(getattr(self, "account", "claude-code"))
        if self.source == "cli":
            return ACP.by_folder.get(STORE.acp_key(self.id))
        return None

    def _bg_cutoff(self):
        """Timestamp at or before which background tasks died (host exit/restart or session reload)."""
        cutoff = self._bg_cleared_at
        acp = self._host_acp()
        if acp and acp.alive() and acp.started:
            cutoff = max(cutoff, acp.started - 5.0)
        return cutoff

    def _host_dead_for_bg(self):
        """True when this session's host process is known not to be running (so no background task can live)."""
        acp = self._host_acp()
        if acp is not None and not acp.alive():
            return True
        if (self.id in STORE.claude or self.id in STORE.board) and not (acp and acp.alive()):
            return True
        return False

    @property
    def background_tasks(self):
        """Tasks this conversation is waiting on in the background (subagents, background commands,
        workflows), each carrying a short human-readable title from its tool description."""
        if self._host_dead_for_bg():
            return []
        cutoff = self._bg_cutoff()
        out = []
        has_child_subagent = False
        for child in STORE.children.get(self.id, []):
            cs = STORE.sessions.get(child)
            if cs and (cs.busy or cs.question):
                has_child_subagent = True
                label = str(cs.meta.get("role") or cs.title or "Subagent").strip()[:60]
                out.append({"id": child, "kind": "subagent", "title": label,
                            "since": cs.updated, "conversation": child})
        if self.steps and now() - self.updated < 2 * 3600:
            for idx in sorted(self.steps)[-12:]:
                (kind, status, _), items = self.steps[idx]
                if kind != 132 or status in DONE or not items or items[0].get("kind") != "tool":
                    continue
                tool = items[0].get("tool") or {}
                name = tool.get("name") or ""
                if name not in self._AGY_BG_TOOLS:
                    continue
                if name == "invoke_subagent" and has_child_subagent:
                    continue
                step_ts = self.step_times.get(idx) or items[0].get("ts") or 0
                if cutoff and step_ts <= cutoff:
                    continue
                out.append({
                    "id": items[0]["id"],
                    "kind": "subagent" if name == "invoke_subagent" else "task",
                    "title": _tool_bg_title(tool),
                    "since": step_ts,
                    "step_id": items[0]["id"],
                })
        return out

    @property
    def pose(self):
        """What the avatar shows: speaking (reply text streaming in), working (thinking or a tool),
        watching (a command or subagent left running in the background), parked (in a wait until a
        message wakes it, or with a schedule armed) or idle."""
        if self.busy:
            return "speaking" if self.streaming and self.tail[-1]["kind"] == "agent" else "working"
        if self.background_tasks or self.subagents_live:
            return "watching"
        return "parked" if (self.working and self.waiting) or self.alarm_due > now() or self.next_wake else "idle"

    @property
    def subagents_live(self):
        """How many subagents it started are at work now (agy's invoke_subagent children, Claude Code's Agent
        calls and background agents). The app loads a chat's overview when this is above 0: such a chat leads
        no board, so `members` stays 0 and a background subagent showed nowhere (2026-12-01)."""
        n = 0
        for child in STORE.children.get(self.id, []):
            cs = STORE.sessions.get(child)
            if cs and (cs.busy or cs.question):
                n += 1
        if isinstance(self, ClaudeSession) and self.has_subagents:
            n += len(self.live_subagents())
        return n

    @property
    def title(self):
        coord = STORE.swarm_of.get(self.id)
        if coord and not self.mine.get("title"):
            name = next((n for n, m in (STORE.swarms.get(coord) or {}).get("members", {}).items()
                         if m.get("conversation_id") == self.id), None)
            if name:
                return STORE.swarms[coord]["members"][name].get("title") or name
        # A CLI coordinator names its swarm after the task, while agy's own title only sums up the
        # first message. In the app the title may be one he typed, so there it stays.
        named = (STORE.swarms.get(self.id) or {}).get("title") if self.source == "cli" else None
        t = self.mine.get("title") or named or self.meta.get("title") or self.meta.get("role") or self.meta.get("agent")
        if not t:
            first = next((i for i in self.db_items if i["kind"] in ("user", "inbox")), None) or \
                next(iter(self.pending), None)
            t = short(first.get("text") or item_fallback_label(first), 40) if first else ""
            t = t or "新对话"
        return t

    @property
    def loaded(self):
        """Loaded into the process that serves the conversation now. Joining a swarm moves a conversation
        to its coordinator's folder, whose agy process has never loaded it: prompting it there without a
        session/load fails with "Session not found"."""
        if self.loaded_in is None:
            return False
        if self.source == "claude":
            return self.loaded_in == getattr(self, "account", "claude-code")
        return self.loaded_in == STORE.acp_key(self.id)

    @loaded.setter
    def loaded(self, value):
        if not value:
            self.loaded_in = None
        elif self.source == "claude":
            self.loaded_in = getattr(self, "account", "claude-code")
        else:
            self.loaded_in = STORE.acp_key(self.id)

    @property
    def subagent_of(self):
        """The conversation that started this one inside a tool call (agy's invoke_subagent), when it is
        not also a board member: the app opens it read-only, never pins or lists it (2026-11-30)."""
        parent = self.meta.get("parent")
        return parent if parent and self.id not in STORE.swarm_of else None

    @property
    def role(self):
        if self.id in STORE.swarm_of or self.id in STORE.spawned_workers or self.meta.get("parent"):
            return "worker"
        return "coordinator" if STORE.members_of(self.id) else "chat"

    @property
    def effective_cwd(self):
        cwd = self.cwd or self.meta.get("cwd")
        if cwd:
            return cwd
        coord = STORE.swarm_of.get(self.id) or self.meta.get("parent")
        if coord and coord != self.id:
            parent = STORE.sessions.get(coord)
            if parent:
                return parent.cwd or parent.meta.get("cwd")
        return None

    @property
    def effective_model(self):
        default = STORE.claude_default if self.source == "claude" else STORE.default_model if self.source == "cli" else None
        return resolve_model_id(self.model or STORE.member_model(self.id) or self.mine.get("model") or default, self.models)

    def summary(self):
        silent = silent_turn_steps(self.steps)
        last = None
        for idx in sorted(self.steps, reverse=True):
            if idx in silent:
                continue
            _, items = self.steps[idx]
            it = next(
                (i for i in reversed(items)
                 if i["kind"] == "user" or (i["kind"] == "agent" and not is_no_reply(i.get("text")))),
                None,
            )
            if it is not None:
                last = it
                break
        if last is None:
            last = next(
                (i for i in reversed(self.db_items)
                 if i["kind"] == "user" or (i["kind"] == "agent" and not is_no_reply(i.get("text")))),
                None,
            ) or next((i for i in reversed(self.pending) if i["kind"] == "user"), None)
        members_n, busy_n = STORE.swarm_counts(self.id) if STORE.members_of(self.id) else (0, 0)
        sort_at, unread_at, read_at = STORE.session_notify_fields(self.id, self.updated)
        pin = False if self.archived else self.mine.get("pinned", self.meta.get("pinned"))  # the time it was pinned (true from older apps)
        asking = STORE.asking_workers(self.id) if STORE.members_of(self.id) else []
        return {
            "id": self.id,
            "title": self.title,
            "cwd": self.effective_cwd,
            "role": self.role,
            "source": self.source,
            "swarm": STORE.swarm_of.get(self.id) or (STORE.spawned_workers.get(self.id) or {}).get("swarm") or self.meta.get("parent") or None,
            "subagent": bool(self.subagent_of),
            "working": self.busy,
            "background": bool(self.background_tasks) and not self.busy,  # a command left running after the answer
            "pose": self.pose,
            "members": members_n,  # for the list: how many it leads, and how many of those are at work
            "busy": busy_n,
            "subagents": self.subagents_live,
            "waiting_on_you": bool(self.question) or bool(asking),
            "asking_workers": asking,
            "pinned": bool(pin),
            "pinned_at": 0.0 if isinstance(pin, bool) or not isinstance(pin, (int, float)) else float(pin),  # pinned rows keep pin order
            "pinned_workers": STORE.pinned_workers(self.id) if STORE.members_of(self.id) else [],
            "section": self.mine.get("section"),
            "updated": self.updated,
            "sort_at": sort_at,
            "unread_at": unread_at,
            "read_at": read_at,
            "preview": short(last.get("text") or item_fallback_label(last), 140) if last else "",
            "model": self.effective_model,
            "engine": "claude" if self.source == "claude" else "agy",
            "shape": self.mine.get("shape"),
            "face": self.mine.get("face"),
            "color": self.mine.get("color"),
        }

    def state(self):
        out = self.summary()
        out["models"] = self.models or (STORE.models if self.source == "cli" else
                                        STORE.claude_models if self.source == "claude" else None)
        out["question"] = self.question
        out["can_send"] = self.source in ("cli", "claude") and not self.subagent_of
        out["next_wake"] = self.next_wake
        out["next_wake_title"] = self.next_wake_title
        out["background_tasks"] = self.background_tasks
        if self.source == "claude":
            out["account"] = getattr(self, "account", "claude-code")
        elif self.source == "cli":
            out["account"] = STORE.agy_account_of(self.id)
        return out

    def page(self, limit=None, before=None, include_swarm=False):
        """Return (detail_dict, has_older, oldest_id) with slimmed items and tail pagination."""
        out = self.state()
        all_items = sorted(self.items(), key=lambda x: x["ord"])
        if before:
            pos = next((i for i, it in enumerate(all_items) if it["id"] == before), None)
            if pos is not None:
                window = all_items[:pos]
            else:
                try:
                    cutoff = float(before)
                    window = [it for it in all_items if it["ord"] < cutoff]
                except ValueError:
                    window = []
        else:
            window = all_items
        if limit is not None:
            has_older = len(window) > limit
            selected = window[-limit:] if limit > 0 else []
        else:
            has_older = False
            selected = window
        oldest_id = selected[0]["id"] if selected else None
        out["items"] = [slim_item(it) for it in selected]
        out["artifacts"] = STORE.session_artifacts(self.id, refresh=True)
        out["progress"] = STORE.progress.get(self.id)
        out["live_summary"] = STORE.live_summary.snapshot(self.id)
        if include_swarm:
            # A standalone Claude Code chat that started subagents gets the overview too: they hang
            # under it there. A worker's subagents already live under its coordinator's swarm_detail.
            claude_subs = isinstance(self, ClaudeSession) and self.has_subagents
            coord = out["swarm"] or (self.id if STORE.members_of(self.id) or claude_subs else None)
            if coord:
                out["swarm_detail"] = STORE.swarm_detail(coord, board_limit=INCLUDE_SWARM_BOARD_LIMIT)
        return out, has_older, oldest_id

    def detail(self, limit=None, before=None, include_swarm=False):
        out, _, _ = self.page(limit=limit, before=before, include_swarm=include_swarm)
        return out

    def flush(self, quiet=False):
        """Send clients what changed since the last flush. `quiet` only notes where things stand."""
        items = self.items()
        v2_snap = {}
        for it in items:
            iid = it["id"]
            if not it.get("live") and iid in self.db_slim_snap:
                v2_snap[iid] = self.db_slim_snap[iid]
            else:
                v2_snap[iid] = json.dumps(slim_item(it), ensure_ascii=False, sort_keys=True)
        changed = [it for it in items if self.snapshot.get(it["id"]) != v2_snap[it["id"]]]
        remove = [i for i in self.snapshot if i not in v2_snap]

        defer_live = False
        if changed and not remove and not quiet and self.turn:
            live_only = all(
                it.get("live") and it.get("kind") in ("agent", "thought") and it["id"] in self.snapshot
                for it in changed
            )
            if live_only and (time.monotonic() - self.last_live_flush) < LIVE_FLUSH_INTERVAL:
                defer_live = True

        if not defer_live:
            if (changed or remove) and not quiet:
                slim_upsert = [slim_item(it) for it in changed]
                if any(it.get("live") and it.get("kind") in ("agent", "thought") for it in changed):
                    self.last_live_flush = time.monotonic()
                EVENTS.emit("items", session=self.id, upsert=slim_upsert, remove=remove)
            self.snapshot = v2_snap

        self.send_state(quiet)
        self.dirty = defer_live
        if changed and not quiet and self.busy:
            STORE.live_summary.maybe_trigger(self.id, items=items)

    def send_state(self, quiet=False):
        """Send clients this conversation's state if it changed since it was last sent."""
        state = self.state()
        self._last_working = bool(state.get("working"))
        models_val = state.get("models")
        models_key = json.dumps(models_val, ensure_ascii=False, sort_keys=True)
        key = json.dumps(state, ensure_ascii=False, sort_keys=True)
        if key != self.state_sent:
            prev_models = self.models_sent
            self.state_sent = key
            self.models_sent = models_key
            if not quiet:
                models_changed = (
                    (prev_models is not None and models_key != prev_models)
                    or (prev_models is None and self.models is not None and self.models != STORE.models)
                )
                payload = state if (models_val is None or models_changed) else {k: v for k, v in state.items() if k != "models"}
                EVENTS.emit("state", session=self.id, state=payload)

    # text streaming in over ACP ------------------------------------------------------------

    def chunk(self, kind, text):
        if any(p.get("kind") == "error" for p in self.pending):
            self.pending = [p for p in self.pending if p.get("kind") != "error"]
        wake = not self.tail_open or not self.tail
        if wake:
            self.read_db()
            STORE.live_seq += 1
            self.tail_group = STORE.live_seq
            self.tail_open = True
        last = self.tail[-1] if self.tail else None
        if last and last["kind"] == kind and last["group"] == self.tail_group:
            last["text"] += text
            last["ts"] = now()
        else:
            STORE.live_seq += 1
            self.tail.append({"id": "live%d" % STORE.live_seq, "ord": 2000000000 + STORE.live_seq, "kind": kind,
                              "text": text, "ts": now(), "live": True, "group": self.tail_group,
                              "base": self.planner_done})
            if len(self.tail) > 4:
                self.tail = self.tail[-4:]
            wake = True
        self.dirty = True
        if wake:
            STORE.wake()



# --- Claude Code conversations ------------------------------------------------------------------
#
# A conversation started from the app's Claude mode runs in Claude Code through claude-agent-acp
# (the Agent SDK's ACP adapter, which spawns the claude binary signed in with the user's own account).
# Its transcript is Claude Code's own file, ~/.claude/projects/<folder>/<id>.jsonl, read the way an
# agy conversation's database is: each line becomes steps of the same kinds (14 a message of
# yours, 15 the model's text or thinking, 132 a tool call, 17 an error), so everything downstream
# (working, unread, push, the transcript) treats both alike. Only conversations started here are
# listed (their ids are kept in claude.json), not every Claude Code session on the Mac.

CLAUDE_PROJECTS = os.path.join(HOME, ".claude", "projects")
NODE = next((p for p in ("/opt/homebrew/bin/node", "/usr/bin/node", "/usr/local/bin/node") if os.path.exists(p)), "node")
CLAUDE_ACP = [NODE, os.path.join(STATE, "claude-acp", "node_modules", "@agentclientprotocol", "claude-agent-acp", "dist", "index.js")]
CLAUDE_SOCKET = os.path.join(STATE, "claude-acp.sock")
CLAUDE_ACCOUNTS_FILE = os.path.join(STATE, "claude-accounts.json")
DEFAULT_CLAUDE_ACCOUNT = {"id": "claude-code", "name": "Claude Code", "usage_name": "Claude", "dir": None, "email": ""}
CLAUDE_ENV = dict(ENV, CLAUDE_CODE_EXECUTABLE=os.path.join(HOME, ".local", "bin", "claude"),
                  CLAUDE_CODE_THINKING_DISPLAY="summarized",
                  CLAUDE_CODE_DISABLE_AUTO_MEMORY="1")


def claude_accounts():
    """Configured Claude Code accounts for this machine. Defaults to one account on the standard
    login slot; when ~/.local/share/agentix/claude-accounts.json lists multiple accounts, each
    gets its own claude-agent-acp host (via CLAUDE_SECURESTORAGE_CONFIG_DIR) and Usage section.
    An account with `token_file` signs in with the long-lived `claude setup-token` in that file
    (CLAUDE_CODE_OAUTH_TOKEN) instead of a login slot: the cloud runtime has no interactive login."""
    try:
        with open(CLAUDE_ACCOUNTS_FILE, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        raw = None
    out = []
    if isinstance(raw, list):
        for entry in raw:
            if not isinstance(entry, dict) or not entry.get("id"):
                continue
            aid = str(entry["id"]).strip()
            if not aid:
                continue
            name = str(entry.get("name") or aid)
            usage_name = str(entry.get("usage_name") or name)
            secure_dir = os.path.expanduser(entry["dir"]) if entry.get("dir") else None
            acc = {"id": aid, "name": name, "usage_name": usage_name,
                   "dir": secure_dir, "email": str(entry.get("email") or "")}
            if entry.get("token_file"):
                acc["token_file"] = os.path.expanduser(entry["token_file"])
            out.append(acc)
    return out or [dict(DEFAULT_CLAUDE_ACCOUNT)]


def claude_account_by_id(engine_id=None):
    accounts = claude_accounts()
    if not engine_id or engine_id == "claude":
        return accounts[0]
    for acc in accounts:
        if acc["id"] == engine_id:
            return acc
    return accounts[0]


def claude_socket(account_id=None):
    aid = claude_account_by_id(account_id)["id"]
    return CLAUDE_SOCKET if aid == "claude-code" else os.path.join(STATE, "claude-acp-%s.sock" % aid)


def _load_dotenv():
    """Read ~/.env (written by bootstrap.py from secret store) so newly added secrets apply to
    freshly spawned engine hosts without waiting for a runner restart."""
    import shlex
    out = {}
    env_path = os.path.join(HOME, ".env")
    try:
        with open(env_path, encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                if k.startswith("export "):
                    k = k[7:].strip()
                if not k:
                    continue
                v = v.strip()
                if v:
                    try:
                        parts = shlex.split(v)
                        v = parts[0] if parts else ""
                    except ValueError:
                        v = v.strip("'\"")
                out[k] = v
    except OSError:
        pass
    return out


def claude_env(account_id=None):
    """`account_id`: an engine id, or the account itself."""
    acc = account_id if isinstance(account_id, dict) else claude_account_by_id(account_id)
    env = dict(CLAUDE_ENV)
    env.update(_load_dotenv())
    # Re-assert runner-owned Claude Code settings on top of ~/.env.
    env["CLAUDE_CODE_EXECUTABLE"] = CLAUDE_ENV["CLAUDE_CODE_EXECUTABLE"]
    env["CLAUDE_CODE_THINKING_DISPLAY"] = CLAUDE_ENV["CLAUDE_CODE_THINKING_DISPLAY"]
    env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = CLAUDE_ENV["CLAUDE_CODE_DISABLE_AUTO_MEMORY"]
    # A runner started from a Claude Code shell of the second account inherits its slot: the first account
    # must not sign in with it.
    env.pop("CLAUDE_SECURESTORAGE_CONFIG_DIR", None)
    env.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
    if acc.get("dir"):
        env["CLAUDE_SECURESTORAGE_CONFIG_DIR"] = acc["dir"]
    token = claude_token(acc)
    if token:
        env["CLAUDE_CODE_OAUTH_TOKEN"] = token
    return env


def claude_token(acc):
    """The setup-token of an account that has a `token_file`, read again each time so a new token applies."""
    if not acc.get("token_file"):
        return None
    try:
        with open(acc["token_file"], encoding="utf-8") as f:
            return f.read().strip() or None
    except OSError:
        return None


def claude_keychain_service(secure_dir=None):
    """macOS Keychain service name Claude Code uses for a given CLAUDE_SECURESTORAGE_CONFIG_DIR."""
    if not secure_dir:
        return "Claude Code-credentials"
    norm = unicodedata.normalize("NFC", os.path.expanduser(secure_dir))
    return "Claude Code-credentials-" + hashlib.sha256(norm.encode("utf-8")).hexdigest()[:8]


def claude_engines_meta():
    models = STORE.claude_models or []
    default = STORE.claude_default
    return [{"id": a["id"], "name": a["name"], "models": models, "model": default} for a in claude_accounts()]


def agy_engines_meta():
    """One entry per Antigravity account. Every account offers the same models (the list agy reported);
    only the Google login behind it differs."""
    models = STORE.models or []
    default = STORE.default_model
    return [{"id": a["id"], "name": a["name"], "models": models, "model": default} for a in agyaccount.accounts()]
# Every Claude Code conversation starts and resumes in bypassPermissions. claude-agent-acp otherwise takes the
# mode from settings, but in a conversation whose folder is ~ it reads ~/.claude/settings.json as project
# settings too and drops their bypassPermissions (an untrusted repo may not escalate), falling back to auto;
# a resume keeps the mode its transcript last had.
CLAUDE_MODE = [{"configId": "mode", "value": "bypassPermissions"}]
# What every Claude Code process of a conversation gets on top of the host's environment. Its dialogs (the offer to
# retry a refused turn on the fallback model) wait 30 minutes for the user, who answers from his phone: Claude Code cancelled
# one after 60 s and the turn ended refused although he had chosen the retry (2026-12-03).
CLAUDE_SESSION_META = {"claudeCode": {"options": {"env": {"CLAUDE_CODE_USER_DIALOG_TIMEOUT_MS": "1800000"}}}}
CLAUDE_SESSIONS = os.path.join(STATE, "claude.json")
BOARD_SESSIONS = os.path.join(STATE, "board.json")
PROGRESS = os.path.join(STATE, "progress.json")  # conversation -> the progress its agent reports on the board
LIVE_SUMMARY_FILE = os.path.join(STATE, "live-summary.json")  # conversation -> ring buffer of live Chinese summaries
# A board group's members, posts and plan, kept the way Antigravity keeps a swarm's, but not in agy's own folder:
# agy wakes a conversation whenever a board file under its brain folder grows, which woke leads again and again.
GROUPS = os.path.join(STATE, "groups.json")
CLAUDE_MODELS_CACHE = os.path.join(STATE, "claude-models.json")
CLAUDE_EFFORTS = ("low", "medium", "high", "xhigh")  # the efforts the app's picker knows
# Models without an effort choice: haiku, and Opus 5 (`claude-opus-5@high` is refused: "Unknown config option: effort").
CLAUDE_NO_EFFORT = re.compile(r"haiku|^claude-opus-5$", re.I)
# Pinned versions offered next to the aliases although claude-agent-acp does not list them: Opus 5, the model Claude
# Code falls back to when Opus 5.5 or Sonnet 5.5 refuses (2026-12-03), which the user wants to pick by hand.
CLAUDE_PINNED = (("claude-opus-5", "Opus 5"),)
CLAUDE_HIDDEN_USER = re.compile(r"\A\s*<(command-name|command-message|local-command-stdout|local-command-caveat|"
                                r"system-reminder|bash-input|bash-stdout|task-notification)>")
# Claude Code's own tools whose card in the app is agy's: the question card and the checklist.
CLAUDE_AS_AGY = {"AskUserQuestion": "ask_question", "TodoWrite": "update_steps"}
CLAUDE_TODO_STATUS = {"pending": "pending", "in_progress": "in_progress", "completed": "done"}


def claude_project_dir(cwd):
    """Claude Code's folder for a working directory: the real path with every other character a dash."""
    return os.path.join(CLAUDE_PROJECTS, re.sub(r"[^A-Za-z0-9]", "-", os.path.realpath(cwd or HOME)))


def iso_seconds(text):
    try:
        return calendar.timegm(time.strptime(str(text)[:19], "%Y-%m-%dT%H:%M:%S"))
    except (TypeError, ValueError):
        return 0


def claude_model_id(model, effort=None):
    return "%s@%s" % (model, effort) if effort else model


def claude_split_model(mid):
    model, _, effort = str(mid or "").partition("@")
    return model, effort or None


def claude_config_options(model=None):
    """Initial configOptions for session/new and session/resume: bypassPermissions, plus model and effort.
    claude-agent-acp otherwise applies ~/.claude/settings.json's `model` ahead of the transcript's model on resume."""
    opts = list(CLAUDE_MODE)
    name, effort = claude_split_model(model)
    if name and name != "default":
        opts.append({"configId": "model", "value": name})
        if effort and not CLAUDE_NO_EFFORT.search(name):
            opts.append({"configId": "effort", "value": effort})
    return opts


def claude_model_after(current, config_options):
    """The app's model id once Claude Code reports these config options (some or all of them), from `current`."""
    opts = {o.get("id"): o for o in config_options or [] if isinstance(o, dict)}
    value = (opts.get("model") or {}).get("currentValue")
    if not value or value == "default":
        return current
    if CLAUDE_NO_EFFORT.search(value):
        return value
    effort = (opts.get("effort") or {}).get("currentValue")
    if effort not in CLAUDE_EFFORTS:
        effort = claude_split_model(current)[1] or "high"
    return claude_model_id(value, effort)


def claude_models(config_options):
    """The model and effort choices of a session's configOptions as the app's model list: one entry
    per model and effort, named "Opus 5.5 (High)" so the picker shows effort as its own choice."""
    opts = {o.get("id"): o for o in config_options or [] if isinstance(o, dict)}
    model, effort = opts.get("model") or {}, opts.get("effort") or {}
    efforts = [e.get("value") for e in effort.get("options") or [] if e.get("value") in CLAUDE_EFFORTS] or list(CLAUDE_EFFORTS)
    out = []
    for m in model.get("options") or []:
        value, name = m.get("value"), m.get("name") or m.get("value")
        if not value or value == "default" or value.startswith("claude-"):
            continue  # the aliases (opus, sonnet, ...) track the latest; pinned versions only clutter the picker
        if CLAUDE_NO_EFFORT.search(value):
            out.append({"id": value, "name": name})
        else:
            out.extend({"id": claude_model_id(value, e), "name": "%s (%s)" % (name, e.capitalize())} for e in efforts)
    if out:
        out.extend({"id": value, "name": name} for value, name in CLAUDE_PINNED if all(m["id"] != value for m in out))
    current = model.get("currentValue")
    cur_effort = effort.get("currentValue") if effort.get("currentValue") in CLAUDE_EFFORTS else "high"
    current = (current if CLAUDE_NO_EFFORT.search(current or "") else claude_model_id(current, cur_effort)) if current else None
    return out, current


def claude_result_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(c.get("text") or "" for c in content if isinstance(c, dict) and c.get("type") == "text")
    return ""


def claude_tool(name, args, status, result=None, use_result=None, full=False):
    """A Claude Code tool call as the app's tool item (see step_items for agy's)."""
    limit = DETAIL_FULL if full or name == "AskUserQuestion" else DETAIL_SHORT
    args = args if isinstance(args, dict) else {}
    board = board_call(name, args)
    given = args
    if board:
        given = board_args(name, args)[1]
        name, args = board[1], board[2]
    shown = CLAUDE_AS_AGY.get(name, name)
    tool = {"name": shown, "status": STEP_STATUS.get(status, "running"), "verb": "", "summary": ""}
    out = claude_result_text(result) if result is not None else ""
    if board:
        if name == "post_message":
            tool["post"] = clip(args["text"], max(limit, BOARD_POST_MAX))
        if args.get("action") == "add":
            tool["member"], tool["post"] = args["name"], clip(args["brief"], max(limit, BOARD_POST_MAX))
        board_result(board[0], tool, args, out, max(limit, BOARD_POST_MAX))
    if name == "Bash":
        tool["command"] = clip(str(args.get("command") or ""), limit)
        tool["cwd"] = ""
        tool["output"] = clip(out, limit)
    else:
        tool["output"] = clip(out, limit)
        if given:
            tool["args"] = clip(json.dumps(given, ensure_ascii=False, indent=1), limit)
    if name == "AskUserQuestion":
        answers = (use_result or {}).get("answers") if isinstance(use_result, dict) else None
        if isinstance(answers, dict):
            qs = args.get("questions") if isinstance(args.get("questions"), list) else []
            tool["output"] = "\n".join("A%d: %s" % (i + 1, answers.get(q.get("question"), ""))
                                       for i, q in enumerate(qs) if isinstance(q, dict))
    if name == "TodoWrite":
        steps = [{"title": " ".join(str(t.get("content") or t.get("activeForm") or "").split()),
                  "status": CLAUDE_TODO_STATUS.get(t.get("status"), "pending")}
                 for t in args.get("todos") or [] if isinstance(t, dict)]
        steps = [x for x in steps if x["title"]]
        if steps:
            tool["steps"] = steps
            args = {"steps": steps}
    try:
        r = tools.row(shown if name in CLAUDE_AS_AGY else name, "", "", args, "", out)
        if tool.get("posts"):
            r["detail"] = tools.board_detail(tool["posts"])
        refused = TOOL_USE_ERROR.match(out) if tool["status"] == "failed" else None
        if refused:  # Claude Code refused the call itself (a tool name that does not exist, bad arguments): say why
            why = refused.group(1)
            r["detail"] = "no such tool" if why.startswith("No such tool") else clip(" ".join(why.split()), 80)
        tool["icon"], tool["act"], tool["detail"] = r["icon"], r["act"], r["detail"]
        tool["doing"], tool["done"] = tools.sentence(r, True), tools.sentence(r)
        tool["summary"] = r["detail"]
    except Exception:
        tool["icon"] = "build"
    return tool


AGENTIX_LOAD = re.compile(r"mcp__(?:plugin_[\w-]*_|claude_ai_)?agentix__")
SUB_TOOL_USE = re.compile(rb'"type": ?"tool_use"')


class ClaudeSession(Session):
    """A Claude Code conversation (see above). Steps are numbered in file order; the file only grows,
    so each pass reads the lines added since the last one."""

    sidechain = False  # a subagent's own transcript is all sidechain lines (ClaudeSubagent)

    def __init__(self, sid, cwd=None, account=None, model=None):
        super().__init__(sid, "claude")
        self.cwd = cwd
        self.account = account or "claude-code"
        if model and claude_split_model(model)[0] != "default":
            self.model = model
        self.pending_model = None
        self._path = None
        self._offset = 0
        self._idx = 0
        self._tools = {}  # tool_use id -> step idx
        self._lines = {}  # step idx -> byte offset of its line (images of a message are read from there)
        self._title = None
        self._sub_stamp = None  # subagent files as last read (see _subagents)
        self._agents = {}  # subagent id -> {name, tool, since, bg, live}: its Agent call and whether it still works
        self._bg_tasks = {}  # background Bash/Monitor task id -> {id, kind, title, since, step_id}
        self._bg_changed = False

    @property
    def db_path(self):
        if self._path and os.path.exists(self._path):
            return self._path
        path = os.path.join(claude_project_dir(self.cwd), self.id + ".jsonl")
        if not os.path.exists(path):
            hits = [p for p in (os.path.join(CLAUDE_PROJECTS, d, self.id + ".jsonl") for d in self._dirs()) if os.path.exists(p)]
            path = hits[0] if hits else path
        self._path = path
        return path

    @staticmethod
    def _dirs():
        try:
            return os.listdir(CLAUDE_PROJECTS)
        except OSError:
            return []

    def _reset(self):
        self.steps.clear()
        self.step_times.clear()
        self._offset = self._idx = 0
        self._tools.clear()
        self._lines.clear()
        self._agents.clear()
        self._bg_tasks.clear()
        self._bg_changed = False
        self._bg_cleared_at = 0.0
        self.db_items = []
        self.db_slim_snap = {}

    def _step(self, kind, status, items, ts, line_at=None):
        self._idx += 1
        idx = self._idx
        for it in items:
            it.setdefault("ts", ts)
            it.setdefault("ord", idx * 4)
        self.steps[idx] = ((kind, status, len(items)), items)
        self.step_times[idx] = ts
        if line_at is not None:
            self._lines[idx] = line_at
        return idx

    def _close_tools(self, status=6):
        """A tool call with no result once something else follows was stopped (the turn was cancelled
        or Claude Code exited under it)."""
        for tid, idx in list(self._tools.items()):
            (kind, st, n), items = self.steps[idx]
            if st not in DONE:
                items[0]["tool"]["status"] = STEP_STATUS[status]
                self.steps[idx] = ((kind, status, n), items)
            self._tools.pop(tid, None)

    def _user_line(self, m, ts, at, changed):
        content = (m.get("message") or {}).get("content")
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else (content if isinstance(content, list) else [])
        texts, media = [], []
        for b in blocks:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_result":
                idx = self._tools.pop(b.get("tool_use_id"), None)
                if idx is None:
                    continue
                (kind, _, n), items = self.steps[idx]
                status = 7 if b.get("is_error") else 3
                use = items[0].pop("_use")
                if use["name"] in ("Agent", "Task"):
                    self._agent_result(b.get("tool_use_id"), use, b.get("content"), ts)
                else:
                    self._bg_result(use, b.get("content"), m.get("toolUseResult"), idx, ts, bool(b.get("is_error")))
                tool = claude_tool(use["name"], use["input"], status, b.get("content"), m.get("toolUseResult"))
                items[0]["tool"] = tool
                items[0]["_use"] = dict(use, result=b.get("content"), use_result=m.get("toolUseResult"))
                self.steps[idx] = ((kind, status, n + 1), items)
                changed.add(idx)
            elif b.get("type") == "text":
                texts.append(b.get("text") or "")
            elif b.get("type") == "image":
                src = b.get("source") or {}
                try:
                    meta = image_meta(base64.b64decode(src.get("data") or ""))
                except (binascii.Error, ValueError):
                    meta = {}
                media.append((src.get("media_type") or "image/png", meta))
        if m.get("isMeta") or m.get("isCompactSummary") or m.get("isVisibleInTranscriptOnly"):
            return
        reports = [t for t in texts if t.lstrip().startswith("<task-notification>")]
        subagents = [self._agent_report(t, ts, changed) for t in reports]
        for t, is_sub in zip(reports, subagents):
            if not is_sub and self._bg_report(t):
                self._bg_changed = True
        if reports and not any(subagents) and (m.get("origin") or {}).get("kind") == "task-notification":
            # A background command or monitor of its own reported while the agent was idle: that started this turn.
            self._close_tools()
            changed.add(self._step(14, 3, [{"id": "s%d" % (self._idx + 1), "kind": "wake", "text": "", "source": "task"}], ts, at))
        text = strip_hidden_blocks("\n".join(t for t in texts if not CLAUDE_HIDDEN_USER.match(t)).strip())
        if text.startswith("[Request interrupted by user"):
            return
        if not text and not media:
            return
        self._close_tools()
        idx = self._idx + 1
        item = {"id": "s%d" % idx, "kind": "user", "text": text}
        if media:
            base = "/v1/sessions/%s/media/s%d" % (quote(self.id, safe=""), idx)
            item["media"] = [{"id": "s%d-%d" % (idx, i), "name": "image-%d.%s" % (i + 1, mime_ext(mt)), "mime": mt,
                              "url": "%s/%d" % (base, i), "thumbUrl": "%s/%d" % (base, i), **meta}
                             for i, (mt, meta) in enumerate(media)]
            item["attachments"] = [x["name"] for x in item["media"]]
        changed.add(self._step(14, 3, board_input(item, self.id), ts, at))

    def _assistant_line(self, m, ts, changed):
        msg = m.get("message") or {}
        content = msg.get("content") if isinstance(msg.get("content"), list) else []
        if m.get("isApiErrorMessage"):
            text = claude_result_text(content) or "出错"
            idx = self._idx + 1
            changed.add(self._step(17, 3, [{"id": "s%d" % idx, "kind": "error", "text": text}], ts))
            return
        for b in content:
            if not isinstance(b, dict):
                continue
            idx = self._idx + 1
            if b.get("type") == "thinking" and (b.get("thinking") or "").strip():
                changed.add(self._step(15, 3, [{"id": "s%dt" % idx, "kind": "thought", "text": b["thinking"].strip()}], ts))
            elif b.get("type") == "text" and (b.get("text") or "").strip():
                text = strip_no_reply_lines(strip_cli_hints(b["text"]))
                if text:
                    changed.add(self._step(15, 3, [{"id": "s%da" % idx, "ord": idx * 4 + 1, "kind": "agent",
                                                    "text": text}], ts))
            elif b.get("type") == "tool_use":
                use = {"name": b.get("name") or "tool", "input": b.get("input") or {}}
                if use["name"] == "ToolSearch" and AGENTIX_LOAD.search(str(use["input"].get("query") or "")):
                    continue  # Claude Code fetching the board tools' schemas: not something the agent did
                item = {"id": "s%d" % idx, "kind": "tool", "text": "", "tool": claude_tool(use["name"], use["input"], None),
                        "_use": use}
                self._tools[b.get("id")] = self._step(132, 1, [item], ts)
                changed.add(self._tools[b.get("id")])

    def load_db(self):
        return True  # a Claude Code file is read a few new lines at a time, in apply_db

    def apply_db(self, plan):
        return self.read_db()

    def read_db(self):
        path = self.db_path
        try:
            st = os.stat(path)
        except OSError:
            return False
        stamp = (st.st_mtime, st.st_size)
        sub_stamp = self._sub_files_stamp()
        if stamp == self.db_stamp:
            if sub_stamp == self._sub_stamp:
                return False
            # Only a subagent wrote: what its running call shows changes, the transcript does not.
            changed = self._subagents(sub_stamp)
            if changed:
                self._publish(changed, st)
            return bool(changed)
        if st.st_size < self._offset:
            self._reset()
        changed = set()
        try:
            with open(path, "rb") as f:
                f.seek(self._offset)
                data = f.read()
        except OSError:
            return False
        end = data.rfind(b"\n") + 1  # a line still being written waits for the next pass
        pos = 0
        for raw in data[:end].split(b"\n"):
            at = self._offset + pos
            pos += len(raw) + 1
            if not raw.strip():
                continue
            try:
                m = json.loads(raw)
            except ValueError:
                continue
            t = m.get("type")
            if t in ("ai-title", "custom-title"):
                self._title = m.get("customTitle") or m.get("aiTitle") or self._title
                continue
            if m.get("isSidechain") and not self.sidechain:
                continue
            ts = iso_seconds(m.get("timestamp"))
            if t == "user":
                self._user_line(m, ts, at, changed)
            elif t == "assistant":
                self._assistant_line(m, ts, changed)
            if ts:
                self.updated = max(self.updated, ts)
        self._offset += end
        self.db_stamp = stamp
        changed |= self._subagents(self._sub_files_stamp())  # what this pass read may have started one
        bg_changed = self._bg_changed
        self._bg_changed = False
        if not changed and not bg_changed and self.db_items:
            return False
        self._publish(changed, st)
        if bg_changed:
            self.dirty = True
        return True

    def _publish(self, changed, st):
        if self._title:
            self.meta["title"] = self._title
        self.updated = max(self.updated, st.st_mtime) if changed else self.updated
        heads = [(idx,) + self.steps[idx][0] for idx in sorted(self.steps)]
        self.retried_steps = set()
        self.db_items = [it for idx, _, _, _ in heads for it in self.steps[idx][1]]
        old_snap = self.db_slim_snap
        fresh = {it["id"] for idx in changed for it in self.steps[idx][1]}
        self.db_slim_snap = {it["id"]: (old_snap.get(it["id"]) if it["id"] not in fresh else None)
                             or json.dumps(slim_item(self._public(it)), ensure_ascii=False, sort_keys=True)
                             for it in self.db_items}
        self.db_items = [self._public(it) for it in self.db_items]
        # The newest finished model response, by step index: a count would go down when agy clears old
        # steps, leaving a streamed tail that waits for it to grow on screen for good.
        self.planner_done = max((h[0] for h in heads if h[1] == 15 and h[2] in DONE), default=-1)
        self.open_planner = set()
        self.user_steps = sum(1 for h in heads if h[1] == 14)

        def tool_name(idx):
            its = self.steps[idx][1]
            return its[0]["tool"]["name"] if its and its[0]["kind"] == "tool" else None

        self.last_step = (heads[-1][1], heads[-1][2], tool_name(heads[-1][0])) if heads else None
        self.running = any(h[2] not in DONE for h in heads[-12:] if h[1] == 132)

    # Subagents. Claude Code writes a subagent's transcript to <conversation>/subagents/agent-<id>.jsonl (with a
    # .meta.json naming the Agent call it serves and its parent subagent), not into the conversation's own file,
    # which stays silent until the call returns. A running Agent call shows the newest step of the deepest
    # subagent working under it, and how many steps they took: without it a long subagent looked stuck for half
    # an hour (2026-11-30).

    def _sub_dir(self):
        return os.path.join(os.path.dirname(self.db_path), self.id, "subagents")

    def _running_agents(self):
        return {tid: idx for tid, idx in self._tools.items()
                if (self.steps[idx][1][0].get("_use") or {}).get("name") in ("Agent", "Task")}

    def _sub_files_stamp(self):
        if not self._running_agents() and not self._watched_background():
            return None
        try:
            return tuple(sorted((e.name, e.stat().st_mtime, e.stat().st_size) for e in os.scandir(self._sub_dir())))
        except OSError:
            return None

    def _subagents(self, stamp):
        self._sub_stamp = stamp
        running = self._running_agents()
        if not running or not stamp:
            return set()
        folder = self._sub_dir()
        metas = {}
        for name, _, _ in stamp:
            if name.endswith(".meta.json"):
                with contextlib.suppress(OSError, ValueError):
                    with open(os.path.join(folder, name)) as f:
                        metas[name[len("agent-"):-len(".meta.json")]] = json.load(f)
        mtimes = {name[len("agent-"):-len(".jsonl")]: mtime for name, mtime, _ in stamp if name.endswith(".jsonl")}
        changed = set()
        for tid, idx in running.items():
            top = next((a for a, m in metas.items() if m.get("toolUseId") == tid), None)
            if not top:
                continue
            under = {top}
            grew = True
            while grew:
                more = {a for a, m in metas.items() if m.get("parentAgentId") in under} - under
                under |= more
                grew = bool(more)
            files = [a for a in under if a in mtimes]
            if not files:
                continue
            newest = max(files, key=lambda a: mtimes[a])
            count, latest = 0, None
            for a in files:
                n, last = self._sub_tail(os.path.join(folder, "agent-%s.jsonl" % a), want=a == newest)
                count += n
                if a == newest:
                    latest = last
            item = self.steps[idx][1][0]
            tool = item["tool"]
            sub = {"steps": count, "doing": latest or "", "at": mtimes[newest]}
            if tool.get("sub") == sub:
                continue
            tool["sub"] = sub
            if latest:
                tool["detail"] = tool["summary"] = latest
            tool["act"] = ["Run subagent", "Run subagent"]
            tool["doing"] = "Subagent: %s" % latest if latest else tool.get("doing")
            changed.add(idx)
        return changed

    # A background Agent call returns at once ("Async agent launched successfully ... agentId: <id>") and the
    # subagent reports later in a <task-notification> naming that id: it works between the two. Most of Claude
    # Code's subagents run this way, so a running Agent call alone missed them (2026-11-30).
    SUB_IDLE = 15 * 60  # a background subagent whose file stayed silent this long died with its Claude Code

    def _agent_result(self, tid, use, content, ts):
        text = claude_result_text(content) if isinstance(content, list) else str(content or "")
        m = re.search(r"agentId: ?([\w-]+)", text)
        if not m:
            return
        args = use.get("input") or {}
        name = str(args.get("description") or args.get("subagent_type") or "Subagent").strip()[:60]
        bg = "Async agent launched" in text
        old = self._agents.get(m.group(1)) or {}
        self._agents[m.group(1)] = {"name": old.get("name") or name, "tool": tid, "since": old.get("since") or ts,
                                    "bg": bg, "live": bg, "reported": 0}

    def _agent_report(self, text, ts, changed):
        aid = (re.search(r"<task-id>([^<]+)</task-id>", text) or [None, ""])[1].strip()
        a = self._agents.get(aid)
        if not a:
            return False  # a background shell's notice, not a subagent's
        a["reported"] = ts or now()
        status = (re.search(r"<status>([^<]+)</status>", text) or [None, ""])[1].strip()
        body = (re.search(r"<result>(.*?)(?:</result>|\Z)", text, re.S) or [None, ""])[1].strip()
        if not body:
            body = (re.search(r"<summary>(.*?)</summary>", text, re.S) or [None, status])[1].strip()
        idx = self._idx + 1
        changed.add(self._step(17, 3, [{"id": "s%d" % idx, "kind": "inbox", "text": body, "sender": a["name"],
                                        "subagent": True, "conversation": "%s~%s" % (self.id, aid)}], ts))
        return True

    _BG_TERMINAL = frozenset(("completed", "failed", "killed", "stopped", "canceled", "cancelled", "error"))
    _BG_BASH_RE = re.compile(
        r"\ACommand (?:running in background with ID:|did not complete within its [^\n]*moved to the background \(ID:)\s*([A-Za-z0-9_-]+)"
    )
    _BG_MON_RE = re.compile(r"\AMonitor[^\n]*?\b(?:ID|task[_ ]?id):\s*([A-Za-z0-9_-]+)", re.I)

    def _bg_result(self, use, content, use_result, idx, ts, is_error):
        name = use.get("name") or ""
        args = use.get("input") or {}
        if name in ("TaskStop", "KillShell", "KillBash"):
            tid = str(args.get("task_id") or args.get("shell_id") or args.get("id") or "").strip()
            if tid and self._bg_tasks.pop(tid, None) is not None:
                self._bg_changed = True
            return
        if is_error or name not in ("Bash", "Monitor"):
            return
        tid = None
        if isinstance(use_result, dict):
            tid = use_result.get("backgroundTaskId") or (use_result.get("taskId") if name == "Monitor" else None)
        if not tid:
            # Anchored fallback for Claude Code's own background acknowledgement line only; never scan
            # arbitrary command stdout (e.g. `cat` output containing "background" and "ID:").
            text = (claude_result_text(content) if isinstance(content, list) else str(content or "")).lstrip()
            m = (self._BG_MON_RE if name == "Monitor" else self._BG_BASH_RE).match(text)
            if m:
                tid = m.group(1)
        if not tid:
            return
        desc = " ".join(str(args.get("description") or "").split()).strip()
        title = clip(desc, 60) if desc else _command_bg_title(args.get("command"))
        self._bg_tasks[str(tid)] = {
            "id": str(tid), "kind": "task", "title": title, "since": ts or now(), "step_id": "s%d" % idx,
        }
        self._bg_changed = True

    def _bg_report(self, text):
        tid = (re.search(r"<task-id>([^<]+)</task-id>", text) or [None, ""])[1].strip()
        if not tid or tid not in self._bg_tasks:
            return False
        status = (re.search(r"<status>([^<]+)</status>", text) or [None, ""])[1].strip().lower()
        if not status or status in self._BG_TERMINAL:
            self._bg_tasks.pop(tid, None)
            return True
        return False

    @property
    def background_tasks(self):
        if self._host_dead_for_bg():
            return []
        cutoff = self._bg_cutoff()
        out = []
        if not self.sidechain:
            for sub in self.live_subagents():
                if cutoff and (sub.get("since") or 0) <= cutoff:
                    continue
                out.append({
                    "id": sub["id"],
                    "kind": "subagent",
                    "title": sub["name"],
                    "since": sub.get("since"),
                    "conversation": sub.get("conversation"),
                })
        t = now()
        for tid, task in list(self._bg_tasks.items()):
            since = task.get("since") or 0
            if (cutoff and since <= cutoff) or t - since > 2 * 3600:
                self._bg_tasks.pop(tid, None)
                continue
            out.append(dict(task))
        return out

    @property
    def has_subagents(self):
        """Started a subagent at some point: its overview lists them (`swarm_detail`)."""
        return not self.sidechain and bool(self._agents or self._running_agents())

    def _watched_background(self):
        """Background subagents whose files are worth a look: not reported yet, or reported lately (one that waits
        on its own background job reports, then carries on)."""
        t = now()
        return {aid: a for aid, a in self._agents.items()
                if a["live"] and (not a["reported"] or t - a["reported"] < self.SUB_IDLE)}

    def _live_background(self):
        """Background subagents at work: unreported, or writing again after their report. One whose file stayed
        silent for SUB_IDLE died with its Claude Code (or finished long ago): it is not looked at again."""
        mtimes, t, out = self._agent_files()[1], now(), {}
        for aid, a in self._watched_background().items():
            mtime = mtimes.get(aid, 0)
            if t - max(mtime, a["since"] or 0) > self.SUB_IDLE:
                a["live"] = False
            elif not a["reported"] or mtime > a["reported"] + 1:
                out[aid] = a
        return out

    def _agent_files(self):
        """Each subagent's .meta.json (with its Agent call's id and its parent subagent) and its file's mtime."""
        folder, metas, mtimes = self._sub_dir(), {}, {}
        for name, mtime, _ in self._sub_stamp or ():
            if name.endswith(".meta.json"):
                with contextlib.suppress(OSError, ValueError):
                    with open(os.path.join(folder, name)) as f:
                        metas[name[len("agent-"):-len(".meta.json")]] = json.load(f)
            elif name.endswith(".jsonl"):
                mtimes[name[len("agent-"):-len(".jsonl")]] = mtime
        return metas, mtimes

    def live_subagents(self):
        """The subagents working under this conversation now: one per running Agent call and one per background
        subagent that has not reported. Its description as the name, its own conversation (`ClaudeSubagent`),
        its newest step, its step count and when it started (`swarm_detail`)."""
        out = []
        metas, mtimes = self._agent_files()
        by_tool = {m.get("toolUseId"): aid for aid, m in metas.items()}
        for tid, idx in self._running_agents().items():
            item = self.steps[idx][1][0]
            args = (item.get("_use") or {}).get("input") or {}
            sub = item["tool"].get("sub") or {}
            name = str(args.get("description") or args.get("subagent_type") or "Subagent").strip()[:60]
            aid = by_tool.get(tid)
            out.append({"id": tid, "name": name, "conversation": "%s~%s" % (self.id, aid) if aid else None,
                        "doing": sub.get("doing") or "", "steps": sub.get("steps") or 0,
                        "since": self.step_times.get(idx) or item.get("ts")})
        for aid, a in self._live_background().items():
            n, last = self._sub_tail(os.path.join(self._sub_dir(), "agent-%s.jsonl" % aid), want=True)
            out.append({"id": aid, "name": a["name"], "conversation": "%s~%s" % (self.id, aid),
                        "doing": last or "", "steps": n, "since": a["since"]})
        return out


    _sub_counts = {}  # path -> (size, steps): a subagent's step count, counted again only as its file grows

    def _sub_tail(self, path, want):
        """How many tool calls a subagent made, and (want) its newest step as a short line."""
        try:
            size = os.path.getsize(path)
            with open(path, "rb") as f:
                seen = self._sub_counts.get(path)
                if seen and seen[0] <= size:
                    f.seek(seen[0])
                    count = seen[1] + len(SUB_TOOL_USE.findall(f.read()))
                else:
                    count = len(SUB_TOOL_USE.findall(f.read()))
                self._sub_counts[path] = (size, count)
                if not want:
                    return count, None
                f.seek(max(0, size - 65536))
                tail = f.read().split(b"\n")
        except OSError:
            return 0, None
        for raw in reversed(tail):
            try:
                m = json.loads(raw)
            except ValueError:
                continue
            if m.get("type") != "assistant":
                continue
            for b in reversed((m.get("message") or {}).get("content") or []):
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "tool_use":
                    t = claude_tool(b.get("name") or "tool", b.get("input") or {}, None)
                    return count, clip(t.get("doing") or t.get("summary") or t["name"], 160)
                if b.get("type") in ("thinking", "text"):
                    text = " ".join(((b.get("thinking") or b.get("text") or "").strip().split("\n") or [""])[0].split())
                    if text:
                        return count, clip(text, 160)
        return count, None

    @staticmethod
    def _public(it):
        return {k: v for k, v in it.items() if k != "_use"} if "_use" in it else it

    def _want_ttft(self, heads):
        pass

    def full_item(self, item_id):
        m = re.match(r"s(\d+)", item_id or "")
        if not m:
            return None
        step = self.steps.get(int(m.group(1)))
        if not step:
            return None
        it = step[1][0]
        use = it.get("_use")
        if not use:
            return self._public(it)
        status = step[0][1]
        return dict(self._public(it), tool=claude_tool(use["name"], use["input"], status, use.get("result"),
                                                       use.get("use_result"), full=True))

    def media_bytes(self, step_idx, media_idx, thumb=False):
        at = self._lines.get(step_idx)
        if at is None:
            raise KeyError("step")
        with open(self.db_path, "rb") as f:
            f.seek(at)
            m = json.loads(f.readline())
        images = [b for b in (m.get("message") or {}).get("content") or [] if isinstance(b, dict) and b.get("type") == "image"]
        if media_idx < 0 or media_idx >= len(images):
            raise KeyError("media")
        src = images[media_idx].get("source") or {}
        data = base64.b64decode(src.get("data") or "")
        return data, src.get("media_type") or sniff_mime(data)


class ClaudeSubagent(ClaudeSession):
    """One Claude Code subagent's transcript, `<conversation>/subagents/agent-<id>.jsonl`, as a read-only
    conversation with the id `<conversation>~<id>` (the app opens a subagent row onto it). Its first message is
    the task its parent gave it, shown as received from the parent."""

    sidechain = True

    def __init__(self, sid, parent):
        self.parent = parent
        super().__init__(sid, parent.cwd)
        self.agent_id = sid.split("~", 1)[1]
        self.meta = {"parent": parent.id, "title": self._name()}

    def _name(self):
        a = self.parent._agents.get(self.agent_id)
        if a:
            return a["name"]
        with contextlib.suppress(OSError, ValueError):
            with open(os.path.join(self.parent._sub_dir(), "agent-%s.meta.json" % self.agent_id)) as f:
                m = json.load(f)
            return str(m.get("description") or m.get("agentType") or "Subagent")[:60]
        return "Subagent"

    @property
    def db_path(self):
        return os.path.join(self.parent._sub_dir(), "agent-%s.jsonl" % self.agent_id)

    def _sub_dir(self):
        return os.path.dirname(self.db_path)  # its own subagents sit beside it

    def _user_line(self, m, ts, at, changed):
        first = not self.steps
        super()._user_line(m, ts, at, changed)
        if first and self.steps:
            for it in self.steps[min(self.steps)][1]:
                if it.get("kind") == "user":
                    it.update(kind="inbox", sender=STORE.board.get(self.parent.id) or self.parent.title or "Claude")
                    it.pop("media", None)
                    it.pop("attachments", None)

    def _publish(self, changed, st):
        super()._publish(changed, st)
        self.meta["title"] = self._name()


def call_swarmd(path, body, timeout=5):
    return shared.swarmd(path, body, timeout=timeout)


def ask_swarmd(body):
    """One call to swarmd about a conversation of this machine; None when the machine has no key or name, or swarmd
    does not answer."""
    try:
        return call_swarmd("agent", body)
    except (OSError, ValueError) as e:
        if not isinstance(e, FileNotFoundError):
            log("swarmd did not answer", e)
        return None


def board_cwd(cwd):
    """A folder as swarmd keeps an agent's: under the home folder as ~/..."""
    cwd = cwd or HOME
    return "~" + cwd[len(HOME):] if cwd == HOME or cwd.startswith(HOME + "/") else cwd


def claude_session_of(tool_use_id):
    """The Claude Code conversation that made a tool call: its transcript has the call before the call is made. Only
    transcripts written in the last 15 minutes are looked at, newest first, each from its last 1 MB."""
    needle, cutoff = tool_use_id.encode(), time.time() - 900
    files = []
    for path in glob.glob(os.path.join(CLAUDE_PROJECTS, "*", "*.jsonl")):
        with contextlib.suppress(OSError):
            mtime = os.path.getmtime(path)
            if mtime >= cutoff:
                files.append((mtime, path))
    for _, path in sorted(files, reverse=True):
        with contextlib.suppress(OSError), open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - (1 << 20)))
            if needle in f.read():
                return os.path.basename(path)[:-len(".jsonl")]
    return None


def board_change(sent, now):
    """How a swarm's board changed since `sent` (both lists of posts as JSON): (None, _) for nothing new,
    ("append", i) when the posts from `now[i]` on are new, ("reset", 0) otherwise.

    The board is a window of the newest posts (300 for a board agent's group), so once it is full every new
    post also drops the oldest: that is still an append. Treating it as a reset sent the whole swarm (420 KB
    for the Work group, 157 members) to every open stream on every post (2026-12-02)."""
    if now == sent:
        return None, 0
    try:
        drop = sent.index(now[0]) if now else len(sent)
    except ValueError:
        return "reset", 0
    kept = len(sent) - drop
    if now[:kept] != sent[drop:]:
        return "reset", 0
    return ("append", kept) if len(now) > kept else (None, 0)


class Store:
    def __init__(self):
        self.lock = threading.RLock()
        self._wake = threading.Event()
        self.sessions = {}
        self.swarms = {}  # coordinator id -> {"title", "members": {...}, "board": [...], ...}
        self._group_bodies = {}  # coordinator id -> last group snapshot from swarmd, persisted in GROUPS
        self._board_seq = 0
        self.swarm_of = {}  # member conversation id -> coordinator id
        # Newly spawned workers whose ownership arrived in `send` before swarmd's group snapshot lands.
        self.spawned_workers = {}  # worker sid -> {"swarm", "name", "title", "ts"}
        self.children = {}  # parent conversation id -> [child ids], from Antigravity's summaries
        self.requests = {}  # request id -> {"event", "answer", "session"}
        self.models = None
        self.default_model = None
        self.live_seq = 0
        self._pending_saved = None  # what pending.json holds, see save_pending
        self.list_sent = None
        self.swarm_members_sent = {}
        self.swarm_member_snaps = {}  # coord -> {member name: serialized}, for v=3 member deltas
        self.swarm_board_sent = {}
        self.swarm_meta_sent = {}
        self.artifacts_by_session = {}  # sid -> [ArtifactSummary, ...]
        self.artifacts_sent = {}  # sid -> json snap
        self.artifact_approvals = {}  # sid -> {rel: {"approvedAt": float, "mtime": float}}
        self._summary_cache = {}  # summaries db path -> (stamp_pair, rows)
        self._ann_cache = {}  # annotation path -> (stamp, note_dict)
        self.org = {"sections": [], "sessions": {}}  # the user's own pins, sections, titles and archive
        self.archive_pending = set()  # busy sessions waiting for their turn to end before archiving + unpinning
        self.notify_state = {"sessions": {}}
        self.presence = {}  # device_id -> {"session": sid, "expires": float}
        self._pending_notify = {}  # sid -> {"idx": int, "kind": int, "due": float, "delay": float}
        self._notified_rids = collections.deque(maxlen=500)
        self._notified_rid_set = set()
        try:
            with open(MODELS_CACHE) as f:
                cache = json.load(f)
            self.models, self.default_model = cache.get("models"), cache.get("model")
        except (OSError, ValueError):
            pass
        try:
            with open(ORGANIZE) as f:
                self.org.update(json.load(f))
        except (OSError, ValueError):
            pass
        # Archived conversations cannot stay pinned (cleans up any legacy archived+pinned entries on startup).
        if any(v.get("archived") and v.get("pinned") for v in self.org["sessions"].values()):
            for v in self.org["sessions"].values():
                if v.get("archived") and v.get("pinned"):
                    v.pop("pinned", None)
            self.save_org()
        # Conversations of Agentix board agents: id -> the agent's name on the board. (Until 2026-11-30 the agent's own
        # MCP address, which the conversation was given; the agentix plugin now reaches swarmd for every conversation.)
        self.board = {}
        self.board_names = {}  # board agent name -> its conversation (any machine), for @name and conversation://<name> links
        self.board_labels = {}  # board agent name -> the name the app shows for it, the text of those links
        self.board_wakes = {}  # conversation id -> unix seconds of earliest scheduled board wake
        self.board_wake_titles = {}  # conversation id -> title of earliest scheduled board wake
        self.progress = {}
        with contextlib.suppress(OSError, ValueError):
            with open(PROGRESS, encoding="utf-8") as f:
                self.progress = json.load(f)
        with contextlib.suppress(OSError, ValueError), open(BOARD_SESSIONS) as f:
            saved = json.load(f)
            self.board, self.board_names = saved.get("agents") or {}, saved.get("names") or {}
            self.board_labels = saved.get("labels") or {}
            self.board_wakes = saved.get("wakes") or {}
            self.board_wake_titles = saved.get("wake_titles") or {}
        self.live_summary = live_summary.LiveSummaryManager(
            emit_fn=lambda sid, snap: EVENTS.emit("live_summary", session=sid, live_summary=snap),
            is_viewer_active_fn=self._has_live_summary_viewer,
            get_items_fn=self._session_items_for_summary,
            state_path=LIVE_SUMMARY_FILE,
        )
        # Antigravity conversations that do not run on the default account: id -> {"account"}. The
        # conversations themselves live in agy's shared databases, so only the account has to be kept.
        self.agy = {}
        with contextlib.suppress(OSError, ValueError), open(AGY_SESSIONS) as f:
            loaded = json.load(f)
            if isinstance(loaded, dict):
                self.agy = loaded
        self.claude = {}  # Claude Code conversations started here: id -> {"cwd", "created"}
        self.claude_models, self.claude_default = None, None
        try:
            with open(CLAUDE_SESSIONS) as f:
                self.claude = json.load(f)
        except (OSError, ValueError):
            pass
        try:
            with open(CLAUDE_MODELS_CACHE) as f:
                cache = json.load(f)
            self.claude_models, self.claude_default = cache.get("models"), cache.get("model")
        except (OSError, ValueError):
            pass
        self._load_artifact_approvals()
        self._load_notify_state()
        self.scanned = threading.Event()
        self._pump_started = False

    def wake(self):
        self._wake.set()

    # notifications, sidebar ordering, unread state & presence ------------------------------

    def _load_notify_state(self):
        state = {"sessions": {}}
        try:
            with open(notify_state_path(), encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                if isinstance(raw.get("sessions"), dict):
                    cleaned = {}
                    for sid, entry in raw["sessions"].items():
                        if isinstance(entry, dict):
                            cleaned[sid] = {
                                "notified_step": int(entry.get("notified_step") or 0),
                                "sort_at": float(entry.get("sort_at") or 0.0),
                                "unread_at": float(entry.get("unread_at") or 0.0),
                                "read_at": float(entry.get("read_at") or 0.0),
                                "alert_at": float(entry.get("alert_at") or 0.0),
                                "dismissed_at": float(entry.get("dismissed_at") or 0.0),
                                "cleared_at": float(entry.get("cleared_at") or 0.0),
                            }
                    state["sessions"] = cleaned
        except (OSError, ValueError, TypeError):
            pass
        self.notify_state = state

    def _save_notify_state(self):
        try:
            _atomic_write_json(notify_state_path(), self.notify_state, ensure_ascii=False, indent=1)
        except OSError as e:
            log("save notify_state failed", e)

    def _session_state_locked(self, sid, default_sort=0.0):
        sessions = self.notify_state["sessions"]
        st = sessions.get(sid)
        if st is None:
            s_val = float(default_sort or 0.0)
            st = {
                "notified_step": 0,
                "sort_at": s_val,
                "unread_at": 0.0,
                "read_at": s_val,
                "alert_at": 0.0,
                "dismissed_at": 0.0,
                "cleared_at": 0.0,
            }
            sessions[sid] = st
        return st

    def idle_for(self, seconds):
        """No conversation is at work, has queued messages, or changed in the last `seconds`."""
        sessions = list(self.sessions.values())
        return not any(s.working or s.pending or now() - (s.updated or 0) < seconds for s in sessions)

    def session_notify_fields(self, sid, fallback_updated=0.0):
        with self.lock:
            st = self.notify_state["sessions"].get(sid)
            if not st:
                return float(fallback_updated or 0.0), 0.0, 0.0
            sort_at = float(st.get("sort_at") or 0.0) or float(fallback_updated or 0.0)
            return sort_at, float(st.get("unread_at") or 0.0), float(st.get("read_at") or 0.0)

    def has_asking_worker(self, coord):
        return bool(self.asking_workers(coord))

    def asking_workers(self, coord):
        """The workers of `coord` on this machine that wait on a question, pinned or not: the app floats the
        unpinned ones under the coordinator's row in the chat list until they are answered. Workers on other
        machines are added by swarmd from those machines' `asking` (`asking_here`)."""
        sw = self.swarms.get(coord) or {}
        out = []
        known = set()
        for name, m in (sw.get("members") or {}).items():
            conv = m.get("conversation_id")
            if not conv or conv == coord:
                continue
            known.add(conv)
            ws = self.sessions.get(conv)
            if m.get("archived") or not ws or ws.archived or not ws.question:
                continue
            out.append({"id": conv, "name": ws.title or m.get("title") or m.get("display_name") or name or "worker"})
        for child in self.children.get(coord, []):
            if child in known or child == coord:
                continue
            known.add(child)
            ws = self.sessions.get(child)
            if ws and not ws.archived and ws.question:
                out.append({"id": child, "name": ws.title or "worker"})
        for conv, w in list(self.spawned_workers.items()):
            if w.get("swarm") != coord or conv in known:
                continue
            ws = self.sessions.get(conv)
            if ws and not ws.archived and ws.question:
                out.append({"id": conv, "name": ws.title or w.get("title") or w.get("name") or "worker"})
        return out

    def asking_here(self):
        """Every worker on this machine waiting on a question, with its coordinator: swarmd adds them to the
        coordinator's row when that runs on another machine (`attachAskingWorkers`)."""
        with self.lock:
            out = []
            for s in self.sessions.values():
                if s.archived or not s.question or s.subagent_of:
                    continue
                coord = self.swarm_of.get(s.id) or (self.spawned_workers.get(s.id) or {}).get("swarm") or s.meta.get("parent")
                if coord and coord != s.id:
                    out.append({"id": s.id, "name": s.title or (self.spawned_workers.get(s.id) or {}).get("title") or "worker", "swarm": coord})
            return out

    def _is_visible_top_level_locked(self, s):
        if s is None or s.archived or s.role == "worker":
            return False
        return bool(s.db_items or s.pending or s.turn)

    def _is_pinned_worker_locked(self, s):
        """A summoned agent pinned under its coordinator in the sidebar (by the user in the app, or by an
        agent's spawn/update). Read live on every check, so a pin or unpin applies to the next reply."""
        if s is None or s.archived or s.role != "worker":
            return False
        if "pinned" in s.mine:
            return bool(s.mine["pinned"])
        if s.meta.get("pinned"):
            return True
        # A worker started from another machine: swarmd's members carry its pin.
        coord = self.swarm_of.get(s.id)
        m = next((m for m in ((self.swarms.get(coord) or {}).get("members") or {}).values()
                  if m.get("conversation_id") == s.id), None)
        return bool(m and m.get("pinned") and not m.get("archived"))

    def _pushes_turns_locked(self, s):
        """Whether a finished turn (or a run that stopped on an error) pushes to the user: every conversation
        the sidebar shows, i.e. top-level chats and the workers pinned under them. An unpinned worker
        stays silent (only its own dot); its coordinator relays what matters (the user, 2026-12-05)."""
        if self._is_pinned_worker_locked(s):
            return True
        return self._is_visible_top_level_locked(s)

    def _unread_count_locked(self):
        count = 0
        sessions_meta = self.notify_state["sessions"]
        for s in self.sessions.values():
            if not self._is_visible_top_level_locked(s):
                continue
            st = sessions_meta.get(s.id)
            if st and float(st.get("unread_at") or 0.0) > float(st.get("read_at") or 0.0):
                count += 1
        return count

    def _prune_presence_locked(self, now_t=None):
        t = now() if now_t is None else float(now_t)
        expired = [did for did, p in self.presence.items() if float(p.get("expires") or 0.0) <= t]
        for did in expired:
            self.presence.pop(did, None)

    def _has_active_viewer_locked(self, sid, now_t=None):
        self._prune_presence_locked(now_t)
        return any(p.get("session") == sid for p in self.presence.values())

    def _has_active_viewer(self, sid):
        with self.lock:
            return self._has_active_viewer_locked(sid)

    def _has_live_summary_viewer(self, sid):
        with self.lock:
            self._prune_presence_locked()
            return any(sid in p.get("live_sessions", ()) for p in self.presence.values())

    def _session_items_for_summary(self, sid):
        with self.lock:
            s = self.sessions.get(sid)
        if not s:
            return []
        try:
            return sorted(s.items(), key=lambda x: x["ord"])
        except Exception:
            return []

    def update_presence(self, device_id, active_session, active, live_visible=None, live_sessions=None):
        if not isinstance(device_id, str) or not device_id.strip():
            raise ValueError("device_id is required")
        did = device_id.strip()[:128]
        sess = active_session.strip() if isinstance(active_session, str) else ""
        t = now()
        visible_set = set()
        if active:
            if isinstance(live_sessions, list):
                visible_set = {str(x).strip() for x in live_sessions if isinstance(x, str) and x.strip()}
            elif live_visible is not None:
                if bool(live_visible) and sess:
                    visible_set = {sess}
            elif sess:
                # Legacy clients that do not report live_visible yet fall back to active_session.
                visible_set = {sess}
        with self.lock:
            self._prune_presence_locked(t)
            if active and (sess or visible_set):
                self.presence[did] = {"session": sess, "expires": t + PRESENCE_TTL, "live_sessions": visible_set}
            else:
                self.presence.pop(did, None)
        for target_sid in visible_set:
            self.live_summary.maybe_trigger(target_sid, force_wake=True)
        return {"ok": True, "ttl": PRESENCE_TTL}

    def _emit_list_locked(self, quiet=False):
        """Tell clients the chat list changed. A row whose own fields changed (title, time, preview,
        unread, pin) goes out as that conversation's `state`. `list`, on which an app fetches the whole
        list with the archive, is only for rows that came or went and for the sections: it used to
        go out about once a second while any agent worked, since every row carries its time."""
        rows = self.listed()
        for row in rows:
            self.sessions[row["id"]].send_state(quiet)
        key = json.dumps([sorted(row["id"] for row in rows), self.org["sections"]], ensure_ascii=False)
        if key != self.list_sent:
            self.list_sent = key
            EVENTS.emit("list")  # at boot too: a list asked for while the files were read was partial

    def _dispatch_apns(self, jobs):
        return  # remote APNs push is omitted in this public snapshot

    def _resolve_notify_target_locked(self, s):
        """Resolve a worker session to its parent coordinator for notification state & clearing."""
        coord_id = self.swarm_of.get(s.id) or s.meta.get("parent")
        if coord_id and coord_id != s.id:
            parent = self.sessions.get(coord_id)
            if parent is not None:
                return parent, [parent.id, s.id]
            return s, [coord_id, s.id]
        return s, [s.id]

    def _recent_cleared_ids_locked(self, exclude_ids, now_t, window=86400.0, limit=16):
        """Return recently cleared session IDs with no newer active alert, to piggyback on clears."""
        excluded = set(exclude_ids or ())
        recent = []
        for sid, st in self.notify_state["sessions"].items():
            if sid in excluded or not isinstance(st, dict):
                continue
            cleared_at = float(st.get("cleared_at") or 0.0)
            if cleared_at <= 0.0 or (now_t - cleared_at) > window:
                continue
            alert_at = float(st.get("alert_at") or 0.0)
            if alert_at > cleared_at:
                continue
            recent.append((cleared_at, sid))
        recent.sort(reverse=True)
        return [sid for _, sid in recent[:limit]]

    def mark_read(self, s, device_id=None, send_clear=True):
        exclude_did = device_id.strip() if isinstance(device_id, str) and device_id.strip() else None
        dispatches = []
        with self.lock:
            target, clear_ids = self._resolve_notify_target_locked(s)
            if target.id != s.id and not s.question:
                # A worker's own dot: reading it leaves the coordinator's reply unread. Only a question
                # it asked was rolled up onto the coordinator.
                target, clear_ids = s, [s.id]
            st = self._session_state_locked(target.id, default_sort=target.updated)
            if target is s and s.role == "worker":
                # Only a pinned worker's replies were pushed; an unpinned worker's dot has none to clear.
                send_clear = send_clear and float(st.get("alert_at") or 0.0) > float(st.get("cleared_at") or 0.0)
            t = now()
            prev_read_at = float(st.get("read_at") or 0.0)
            unread_at = float(st.get("unread_at") or 0.0)
            alert_at = float(st.get("alert_at") or 0.0)
            cleared_at = float(st.get("cleared_at") or 0.0)
            was_unread = unread_at > prev_read_at
            had_pending_alert = alert_at > cleared_at

            new_read_at = max(
                prev_read_at,
                unread_at,
                float(st.get("sort_at") or 0.0),
                t,
            )
            st["read_at"] = new_read_at
            should_clear = bool(send_clear and (had_pending_alert or was_unread))
            if should_clear:
                st["cleared_at"] = max(cleared_at, alert_at, t)
            if target.id != s.id:
                worker_st = self.notify_state["sessions"].get(s.id)
                if isinstance(worker_st, dict):
                    w_unread = float(worker_st.get("unread_at") or 0.0)
                    w_alert = float(worker_st.get("alert_at") or 0.0)
                    worker_st["read_at"] = max(float(worker_st.get("read_at") or 0.0), w_unread, t)
                    if w_alert > 0.0 or w_unread > 0.0:
                        worker_st["cleared_at"] = max(float(worker_st.get("cleared_at") or 0.0), w_alert, t)
            self._save_notify_state()
            target.dirty = True
            self._touch_coordinator_locked(target)
            target.flush(quiet=False)
            self._emit_list_locked()
            badge = self._unread_count_locked()
            if should_clear:
                extra = [cid for cid in clear_ids if cid != target.id]
                extra.extend(self._recent_cleared_ids_locked(clear_ids, t))
                dispatches.append({
                    "kind": "clear",
                    "session_id": target.id,
                    "badge": badge,
                    "extra_session_ids": extra or None,
                })
            read_at = st["read_at"]
            target_id = target.id
        self._dispatch_apns(dispatches)
        return {
            "ok": True,
            "session_id": target_id,
            "read_at": read_at,
            "unread_count": badge,
            "cleared": bool(dispatches),
        }

    def dismiss_notifications(self, s, device_id=None):
        """Dismiss delivered notifications across devices without marking the session read."""
        exclude_did = device_id.strip() if isinstance(device_id, str) and device_id.strip() else None
        dispatches = []
        with self.lock:
            target, clear_ids = self._resolve_notify_target_locked(s)
            own = self.notify_state["sessions"].get(s.id) or {}
            if target.id != s.id and not s.question and float(own.get("alert_at") or 0.0) > float(own.get("cleared_at") or 0.0):
                target, clear_ids = s, [s.id]  # a pinned worker's own pushed reply; else its coordinator's
            st = self._session_state_locked(target.id, default_sort=target.updated)
            t = now()
            prev_read_at = float(st.get("read_at") or 0.0)
            prev_dismissed_at = float(st.get("dismissed_at") or 0.0)
            unread_at = float(st.get("unread_at") or 0.0)
            alert_at = float(st.get("alert_at") or 0.0)
            cleared_at = float(st.get("cleared_at") or 0.0)

            had_pending_alert = alert_at > cleared_at
            was_undismissed_unread = (alert_at == 0.0) and (unread_at > max(prev_read_at, prev_dismissed_at))
            should_clear = had_pending_alert or was_undismissed_unread

            st["dismissed_at"] = max(prev_dismissed_at, alert_at, unread_at, t)
            if should_clear:
                st["cleared_at"] = max(cleared_at, alert_at, t)
            self._save_notify_state()
            badge = self._unread_count_locked()
            if should_clear:
                extra = [cid for cid in clear_ids if cid != target.id]
                extra.extend(self._recent_cleared_ids_locked(clear_ids, t))
                dispatches.append({
                    "kind": "clear",
                    "session_id": target.id,
                    "badge": badge,
                    "extra_session_ids": extra or None,
                })
            dismissed_at = st["dismissed_at"]
            target_id = target.id
        self._dispatch_apns(dispatches)
        return {
            "ok": True,
            "session_id": target_id,
            "dismissed_at": dismissed_at,
            "unread_count": badge,
            "cleared": bool(dispatches),
        }

    def notification_sync_state(self):
        """Return server-authoritative cleared and active-alert session IDs for foreground cleanup."""
        with self.lock:
            active_alerts = []
            cleared = set()
            for sid, st in self.notify_state["sessions"].items():
                if not isinstance(st, dict):
                    continue
                alert_at = float(st.get("alert_at") or 0.0)
                read_at = float(st.get("read_at") or 0.0)
                dismissed_at = float(st.get("dismissed_at") or 0.0)
                cleared_at = float(st.get("cleared_at") or 0.0)
                unread_at = float(st.get("unread_at") or 0.0)
                handled_at = max(read_at, dismissed_at, cleared_at)
                if not self._pushes_turns_locked(self.sessions.get(sid)):
                    if alert_at > 0.0 or handled_at > 0.0 or unread_at > 0.0:
                        cleared.add(sid)
                    continue
                if alert_at > 0.0:
                    if alert_at > handled_at:
                        active_alerts.append(sid)
                    else:
                        cleared.add(sid)
                elif handled_at > 0.0 and handled_at >= unread_at:
                    cleared.add(sid)
            # Propagate cleared coordinator IDs to their child workers too
            for wid, coord_id in self.swarm_of.items():
                if coord_id in cleared and wid not in active_alerts:
                    cleared.add(wid)
            badge = self._unread_count_locked()
        return {
            "active_alerts": sorted(active_alerts),
            "cleared": sorted(cleared),
            "unread_count": badge,
        }

    def _step_event_ts(self, s, idx, item):
        ts = s.step_times.get(idx) or (item.get("ts") if isinstance(item, dict) else 0) or 0
        if ts > 0:
            return float(ts)
        return float(s.updated or 0.0)

    def _latest_notifiable_step(self, s):
        silent = silent_turn_steps(s.steps)
        for idx in sorted(s.steps, reverse=True):
            (kind, status, _), items = s.steps[idx]
            if kind == 15 and status in DONE and idx not in silent:
                agent_item = next(
                    (it for it in reversed(items) if it.get("kind") == "agent" and (it.get("text") or "").strip()),
                    None,
                )
                if agent_item is not None:
                    return idx, 15, agent_item, self._step_event_ts(s, idx, agent_item)
            elif kind == 17 and status in DONE and idx not in s.retried_steps:
                err_item = next((it for it in reversed(items) if it.get("kind") == "error"), None)
                if err_item is not None:
                    return idx, 17, err_item, self._step_event_ts(s, idx, err_item)
        return None

    def _latest_worker_output_step(self, s):
        """A worker's newest message for the user to read: a board post or a finished reply (or the error
        it stopped on). Checks, tool runs, waits and NO_REPLY turns are not; a watcher waking every
        few minutes to look around would otherwise light its row on every round."""
        silent = silent_turn_steps(s.steps)
        for idx in sorted(s.steps, reverse=True):
            (kind, status, _), items = s.steps[idx]
            if status not in DONE:
                continue
            tool = items[0].get("tool") if items and items[0].get("kind") == "tool" else None
            if tool and tool.get("name") in ("post_message", "send_message") and idx not in silent:
                return idx, self._step_event_ts(s, idx, items[0])
            if kind == 15 and idx not in silent and any(it.get("kind") == "agent" and (it.get("text") or "").strip() for it in items):
                return idx, self._step_event_ts(s, idx, items[-1])
            if kind == 17 and idx not in s.retried_steps:
                return idx, self._step_event_ts(s, idx, items[0] if items else None)
        return None

    def _process_worker_unread_locked(self, s, st, wall):
        """A worker turns unread (its own row's dot; no push, not in the badge) once it rests after a
        message. The coordinator relays what matters, so only the pinned rows show this dot."""
        if s.busy:
            return False
        latest = self._latest_worker_output_step(s)
        if not latest or latest[0] <= int(st.get("notified_step") or 0):
            return False
        idx, event_ts = latest
        st["notified_step"] = idx
        if (event_ts > 0 and wall - event_ts > MAX_NOTIFY_AGE) or self._has_active_viewer_locked(s.id, wall):
            st["read_at"] = max(float(st.get("read_at") or 0.0), float(st.get("unread_at") or 0.0), wall)
        else:
            st["unread_at"] = max(float(st.get("unread_at") or 0.0), wall)
        s.dirty = True
        self._touch_coordinator_locked(s)
        return True

    def _touch_coordinator_locked(self, s):
        coord = self.sessions.get(self.swarm_of.get(s.id) or s.meta.get("parent") or "")
        if coord is not None and coord is not s:
            coord.dirty = True  # its row carries the pinned workers' dots

    def _backfill_sort_at(self, s):
        silent = silent_turn_steps(s.steps)
        for idx in sorted(s.steps, reverse=True):
            (kind, status, _), items = s.steps[idx]
            if kind == 14:
                it = next((i for i in items if i.get("kind") == "user"), None)
                if it is not None:
                    ts = self._step_event_ts(s, idx, it)
                    if ts > 0:
                        return ts
            elif kind == 15 and status in DONE and idx not in silent:
                it = next((i for i in reversed(items) if i.get("kind") == "agent" and (i.get("text") or "").strip()), None)
                if it is not None:
                    ts = self._step_event_ts(s, idx, it)
                    if ts > 0:
                        return ts
            elif kind == 132:
                it = next((i for i in items if i.get("kind") == "tool" and (i.get("tool") or {}).get("name") == "ask_question"), None)
                if it is not None:
                    ts = self._step_event_ts(s, idx, it)
                    if ts > 0:
                        return ts
            elif kind == 17 and status in DONE and idx not in s.retried_steps:
                it = next((i for i in items if i.get("kind") == "error"), None)
                if it is not None:
                    ts = self._step_event_ts(s, idx, it)
                    if ts > 0:
                        return ts
        return float(s.updated or 0.0)

    def _mark_user_activity_locked(self, s, ts=None):
        t = now() if ts is None else float(ts)
        st = self._session_state_locked(s.id, default_sort=t)
        st["sort_at"] = max(float(st.get("sort_at") or 0.0), t)
        st["read_at"] = max(float(st.get("read_at") or 0.0), float(st.get("unread_at") or 0.0), st["sort_at"])
        self._pending_notify.pop(s.id, None)
        s.dirty = True
        self._save_notify_state()

    def _sender_locked(self, s):
        """Who a pushed message is from, for the app to show as the sender (its mark and name):
        the same fields the app picks a mark from. An agent (a swarm member or a board agent) is keyed
        by its name, which its mark is drawn from; any other conversation by its id."""
        mine = s.mine
        coord = self.swarm_of.get(s.id)
        member = next(((n, m) for n, m in ((self.swarms.get(coord) or {}).get("members") or {}).items()
                       if m.get("conversation_id") == s.id), None) if coord else None
        agent = next((n for n, sid in self.board_names.items() if sid == s.id), None)
        key = agent or (member[0] if member else None)
        out = {"id": s.id, "name": s.title, "key": key or s.id, "member": bool(key)}
        if member and not agent and member[1].get("role"):
            out["role"] = member[1]["role"]
        for k in ("shape", "face", "color"):
            if mine.get(k):
                out[k] = mine[k]
        return out

    def _prepare_question_notify_locked(self, s, question, rid):
        if rid in self._notified_rid_set:
            return None
        self._notified_rid_set.add(rid)
        if len(self._notified_rids) == self._notified_rids.maxlen:
            old = self._notified_rids.popleft()
            self._notified_rid_set.discard(old)
        self._notified_rids.append(rid)

        coord_id = self.swarm_of.get(s.id) or s.meta.get("parent")
        is_worker = bool(coord_id and coord_id != s.id)
        target_id = coord_id if is_worker else s.id
        parent = self.sessions.get(coord_id) if is_worker else None
        if is_worker and parent is None:
            return None
        target_session = parent or s
        if target_session.archived or target_session.role == "worker":
            return None

        t = now()
        st = self._session_state_locked(target_id, default_sort=target_session.updated)
        st["sort_at"] = max(float(st.get("sort_at") or 0.0), t)
        target_session.dirty = True

        if self._has_active_viewer_locked(s.id, t):
            st["read_at"] = max(float(st.get("read_at") or 0.0), float(st.get("unread_at") or 0.0), st["sort_at"])
            self._save_notify_state()
            TELEMETRY.record("notify_suppressed", session=target_id, reason="presence", request_id=rid)
            return None

        st["unread_at"] = max(float(st.get("unread_at") or 0.0), st["sort_at"])
        st["alert_at"] = max(float(st.get("alert_at") or 0.0), t)
        self._save_notify_state()

        badge = self._unread_count_locked()
        title = target_session.title
        subtitle = ("%s needs your answer" % s.title) if is_worker else "Needs your answer"
        qs = question.get("questions") or []
        raw_q = ""
        if qs and isinstance(qs[0], dict):
            raw_q = str(qs[0].get("title") or "").strip()
            if len(qs) > 1 and raw_q:
                raw_q = "%s (+%d more)" % (raw_q, len(qs) - 1)
        if not raw_q:
            raw_q = str(question.get("title") or "").strip()
        if not raw_q or raw_q == "需要你的回答":
            body = "Waiting for your response"
        else:
            body = clean_notification_text(raw_q) or "Waiting for your response"

        user_info = {"kind": "question", "session_id": target_id, "request_id": rid, "sender": self._sender_locked(s)}
        if is_worker:
            user_info["worker_id"] = s.id

        return {
            "kind": "alert",
            "title": title,
            "subtitle": subtitle,
            "body": body,
            "thread_id": target_id,
            "category": "SWARM_QUESTION",
            "interruption_level": "time-sensitive",
            "collapse_id": "q-%s" % target_id,
            "badge": badge,
            "user_info": user_info,
            "session_id": target_id,
        }

    def next_notify_wait(self):
        with self.lock:
            if not self._pending_notify:
                return None
            now_mono = time.monotonic()
            return max(0.0, min(p["due"] - now_mono for p in self._pending_notify.values()))

    def process_notifications(self, boot=False, now_mono=None):
        """Evaluate turn completion, user activity, boot watermarks, and debounce timers.

        Must be called under self.lock or acquires self.lock safely.
        Returns (dispatches, list_changed).
        """
        mono = time.monotonic() if now_mono is None else float(now_mono)
        wall = now()
        dispatches = []
        state_dirty = False
        list_changed = False

        with self.lock:
            sessions_meta = self.notify_state["sessions"]
            for s in list(self.sessions.values()):
                if s.archived:
                    self._pending_notify.pop(s.id, None)
                    continue

                if s._prev_turn and not s.turn:
                    s._turn_dropped_at = mono
                s._prev_turn = bool(s.turn)

                max_user_step = max(
                    (idx for idx, ((k, _, _), items) in s.steps.items()
                     if k == 14 and any(it.get("kind") == "user" for it in items)),
                    default=0,
                )
                # A pinned worker is in the sidebar, so it notifies like a top-level chat; an unpinned one
                # only lights its own dot.
                is_worker = s.role == "worker" and not self._is_pinned_worker_locked(s)
                latest = self._latest_worker_output_step(s) if is_worker else self._latest_notifiable_step(s)

                if s.id not in sessions_meta:
                    if not (boot or s.steps or s.updated > 0 or s.pending):
                        continue
                    backfill = self._backfill_sort_at(s)
                    if boot:
                        sessions_meta[s.id] = {
                            "notified_step": latest[0] if latest else 0,
                            "sort_at": float(backfill),
                            "unread_at": 0.0,
                            "read_at": float(backfill),
                            "alert_at": 0.0,
                            "dismissed_at": 0.0,
                            "cleared_at": 0.0,
                        }
                        s._seen_user_step = max_user_step
                        state_dirty = True
                        continue
                    init_ts = float(backfill or wall)
                    sessions_meta[s.id] = {
                        "notified_step": 0,
                        "sort_at": init_ts,
                        "unread_at": 0.0,
                        "read_at": init_ts,
                        "alert_at": 0.0,
                        "dismissed_at": 0.0,
                        "cleared_at": 0.0,
                    }
                    s._seen_user_step = max_user_step
                    state_dirty = True
                    s.dirty = True
                    list_changed = True

                st = sessions_meta[s.id]

                # Event 1: new user message (kind=14) landed in DB
                if max_user_step > s._seen_user_step:
                    s._seen_user_step = max_user_step
                    if not boot and not is_worker:
                        st["sort_at"] = max(float(st.get("sort_at") or 0.0), wall)
                        st["read_at"] = max(
                            float(st.get("read_at") or 0.0),
                            float(st.get("unread_at") or 0.0),
                            st["sort_at"],
                        )
                        self._pending_notify.pop(s.id, None)
                        state_dirty = True
                        s.dirty = True
                        list_changed = True

                if is_worker:
                    if s.source == "cli" and self._process_worker_unread_locked(s, st, wall):
                        state_dirty = list_changed = True
                    continue

                # Event 2: a sidebar conversation's turn completion or fatal unretried error
                if s.source not in ("cli", "claude") or not self._pushes_turns_locked(s):
                    self._pending_notify.pop(s.id, None)
                    continue

                # `busy`, not `working`: agy keeps a turn open after its final answer (and while it
                # parks in swarm_wait) until the next message, so a check on the open turn never let
                # a finished reply mark the chat unread.
                if s.busy:
                    self._pending_notify.pop(s.id, None)
                    continue

                notified_step = int(st.get("notified_step") or 0)
                if not latest or latest[0] <= notified_step:
                    self._pending_notify.pop(s.id, None)
                    continue

                idx, step_kind, item, event_ts = latest

                # Stale guard: never send overdue push for turns older than MAX_NOTIFY_AGE
                if event_ts > 0 and (wall - event_ts) > MAX_NOTIFY_AGE:
                    st["notified_step"] = idx
                    if event_ts > float(st.get("sort_at") or 0.0):
                        st["sort_at"] = float(event_ts)
                    self._pending_notify.pop(s.id, None)
                    state_dirty = True
                    s.dirty = True
                    list_changed = True
                    continue

                is_swarm_wait = bool(s.last_step and s.last_step[0] == 132 and s.last_step[2] == "swarm_wait")
                turn_just_dropped = bool(s._turn_dropped_at and (mono - s._turn_dropped_at) < 10.0)
                delay = TURN_DEBOUNCE_FAST if (is_swarm_wait or turn_just_dropped) else TURN_DEBOUNCE_SLOW

                pend = self._pending_notify.get(s.id)
                if pend is None or pend["idx"] != idx:
                    self._pending_notify[s.id] = {"idx": idx, "kind": step_kind, "due": mono + delay, "delay": delay}
                    continue
                if delay < pend["delay"]:
                    pend["delay"] = delay
                    pend["due"] = min(pend["due"], mono + delay)
                if mono < pend["due"]:
                    continue

                # Debounce window elapsed and session is still idle: fire!
                self._pending_notify.pop(s.id, None)
                s._turn_dropped_at = 0.0
                st["notified_step"] = idx
                st["sort_at"] = max(float(st.get("sort_at") or 0.0), wall)
                state_dirty = True
                s.dirty = True
                list_changed = True

                if self._has_active_viewer_locked(s.id, wall):
                    st["read_at"] = max(
                        float(st.get("read_at") or 0.0),
                        float(st.get("unread_at") or 0.0),
                        st["sort_at"],
                    )
                    TELEMETRY.record("notify_suppressed", session=s.id, reason="presence", step=idx)
                    continue

                st["unread_at"] = max(float(st.get("unread_at") or 0.0), st["sort_at"])
                st["alert_at"] = max(float(st.get("alert_at") or 0.0), wall)

                if step_kind == 17:
                    raw_err = (item.get("text") or "").strip()
                    if not raw_err or raw_err == "出错":
                        body = "The run stopped with an error."
                    else:
                        body = clean_notification_text(raw_err) or "The run stopped with an error."
                    subtitle = "Run failed"
                    notif_kind = "error"
                else:
                    body = clean_notification_text(item.get("text") or "") or "Finished"
                    subtitle = folder_label(s.effective_cwd)
                    notif_kind = "turn"

                dispatches.append({
                    "kind": "alert",
                    "title": s.title,
                    "subtitle": subtitle,
                    "body": body,
                    "thread_id": s.id,
                    "category": "SWARM_REPLY",
                    "interruption_level": "active",
                    "collapse_id": "turn-%s" % s.id,
                    "badge": None,  # filled below after all sessions update unread_at
                    "user_info": {"kind": notif_kind, "session_id": s.id, "step_id": item["id"],
                                  "sender": self._sender_locked(s)},
                    "session_id": s.id,
                })

            if state_dirty:
                self._save_notify_state()
            if dispatches:
                badge = self._unread_count_locked()
                for job in dispatches:
                    job["badge"] = badge

        return dispatches, list_changed

    # the catalog ---------------------------------------------------------------------------

    def get(self, sid, source=None):
        if not valid_sid(sid):
            raise KeyError(sid)
        with self.lock:
            s = self.sessions.get(sid)
            if s is None and sid in self.claude:
                info = self.claude[sid]
                s = self.sessions[sid] = ClaudeSession(sid, info.get("cwd"), info.get("account"), model=info.get("model"))
            if s is None and "~" in sid and sid.split("~", 1)[0] in self.claude:
                parent = self.sessions.get(sid.split("~", 1)[0]) or self.get(sid.split("~", 1)[0])
                s = self.sessions[sid] = ClaudeSubagent(sid, parent)
            if s is None:
                if source is None:
                    def _has_db(root):
                        conv_dir = os.path.join(root, "conversations")
                        safe = within_dir(conv_dir, os.path.join(conv_dir, sid + ".db"))
                        return bool(safe and os.path.isfile(safe))
                    source = next((k for k, d in DIRS.items() if _has_db(d)), None)
                if source is None:
                    raise KeyError(sid)
                s = self.sessions[sid] = Session(sid, source)
            return s

    def catalog(self):
        """Find conversations on disk and what Antigravity knows about them."""
        found = {}
        for source, root in DIRS.items():
            try:
                names = os.listdir(os.path.join(root, "conversations"))
            except OSError:
                continue
            for name in names:
                if name.endswith(".db"):
                    found.setdefault(name[:-3], source)
        info = {}
        for source, root in DIRS.items():
            sum_path = os.path.join(root, "conversation_summaries.db")
            stamp = (_file_stamp(sum_path), _file_stamp(sum_path + "-wal"))
            if stamp[0] is None:
                self._summary_cache.pop(sum_path, None)
                continue
            cached = self._summary_cache.get(sum_path)
            if cached and cached[0] == stamp:
                rows = cached[1]
            else:
                try:
                    rows = with_db(sum_path, lambda con: [
                        row[:-1] + (subagent_role(row[-1]),) for row in con.execute(
                            "select conversation_id, title, workspace_uris, agent_name, parent_conversation_id,"
                            " step_count, app_data_dir, raw_summary from conversation_summaries")])
                except sqlite3.Error as e:
                    log("summaries unreadable in %s: %s" % (source, e))
                    continue
                self._summary_cache[sum_path] = (stamp, rows)
            for sid, title, uris, agent, parent, steps, app_dir, role in rows:
                if sid in info and source != found.get(sid):
                    continue
                cwd = None
                try:
                    uri = (json.loads(uris or "[]") or [None])[0]
                    cwd = uri[len("file://"):] if uri and uri.startswith("file://") else None
                except ValueError:
                    pass
                info[sid] = {"title": title, "cwd": cwd, "agent": agent, "role": role, "parent": parent, "steps": steps}
        notes = {}
        live_ann = set()
        for sid, source in found.items():
            ann_path = os.path.join(DIRS[source], "annotations", sid + ".pbtxt")
            live_ann.add(ann_path)
            astamp = _file_stamp(ann_path)
            if astamp is None:
                self._ann_cache.pop(ann_path, None)
                continue
            cached = self._ann_cache.get(ann_path)
            if cached and cached[0] == astamp:
                note = cached[1]
            else:
                note = read_annotation(ann_path)
                self._ann_cache[ann_path] = (astamp, note)
            if note:
                notes[sid] = note
        for stale_p in set(self._ann_cache) - live_ann:
            self._ann_cache.pop(stale_p, None)
        children = {}
        with self.lock:
            for sid in self.claude:
                s = self.get(sid)
                meta = {k: v for k, v in (("title", s._title), ("cwd", s.cwd)) if v}
                if meta != s.meta:
                    s.meta = meta
                    s.dirty = True
                found[sid] = "claude"
            for sid, source in found.items():
                if source == "claude":
                    continue
                s = self.get(sid, source)
                meta = dict(info.get(sid) or {})
                note = notes.get(sid)
                if note:
                    meta.update({k: v for k, v in note.items() if v})
                if meta != s.meta:
                    s.meta = meta
                    s.dirty = True
                if meta.get("parent"):
                    children.setdefault(meta["parent"], []).append(sid)
            for sid, s in list(self.sessions.items()):
                if sid not in found and s.db_stamp is not None and not s.turn and not s.pending and s.source != "claude":
                    self.sessions.pop(sid, None)
                    self._pending_notify.pop(sid, None)
            self.children = children
            org_dirty = False
            for s in self.sessions.values():
                if s.archived and s.mine.get("pinned", s.meta.get("pinned")):
                    mine = self.org["sessions"].setdefault(s.id, {})
                    if s.meta.get("pinned"):
                        mine["pinned"] = False
                    else:
                        mine.pop("pinned", None)
                    s.dirty = True
                    org_dirty = True
            if org_dirty:
                self.save_org()

    def listed(self):
        out = []
        for s in self.sessions.values():
            if not self._is_visible_top_level_locked(s):
                continue
            out.append(s.summary())
        # Pins from apps that sent `true` get a time once, in the order they showed then (newest activity first).
        old = sorted((x for x in out if x["pinned"] and not x["pinned_at"]), key=lambda x: -(x.get("sort_at") or x["updated"] or 0))
        for i, x in enumerate(old):
            x["pinned_at"] = self.org["sessions"].setdefault(x["id"], {})["pinned"] = float(i + 1)
        if old:
            self.save_org()
        # Pinned chats stay in pin order, whatever arrives; the rest follow the latest activity.
        out.sort(key=lambda x: (0, x["pinned_at"], x["id"]) if x["pinned"] else (1, -(x.get("sort_at") or x["updated"] or 0), x["id"]))
        return out

    def list(self):
        with self.lock:
            return self.listed()

    def archived_list(self):
        """Archived top-level conversations, newest first. Their files are not read while archived,
        so the title comes from the user's or agy's own metadata and the time from the file."""
        with self.lock:
            out = []
            for s in self.sessions.values():
                if not s.archived or s.role == "worker":
                    continue
                row = s.summary()
                if not row["updated"]:
                    try:
                        row["updated"] = os.stat(s.db_path).st_mtime
                    except OSError:
                        pass
                out.append(row)
        out.sort(key=lambda x: -(x.get("sort_at") or x["updated"] or 0))
        return out

    def read_files(self, boot=False):
        """Re-read the conversations whose files changed, one at a time: each is parsed without the lock and
        taken under it, so requests are served in between. At startup the newest go first and swarm workers
        last, so what you open first is ready first; a conversation you open before its turn is read then."""
        def newest(s):
            with contextlib.suppress(OSError):
                return os.stat(s.db_path).st_mtime
            return 0.0

        with self.lock:
            sessions = [s for s in self.sessions.values() if not (s.archived and not s.snapshot)]
            if boot:
                sessions.sort(key=lambda s: (s.role == "worker", -newest(s)))
        for s in sessions:
            try:
                plan = s.load_db()
            except Exception:
                log("read failed", s.id, traceback.format_exc())
                continue
            if plan is not None:
                with self.lock:
                    if s.apply_db(plan):
                        s.dirty = True

    def pump(self):
        """Follow the files: re-read what changed and tell clients."""
        self._pump_started = True
        boot = True
        last_poll = 0.0
        last_scan = 0.0
        last_cleanup = 0.0
        last_telemetry = 0.0
        while True:
            has_active_tail = False
            pending_dispatches = []
            t = time.monotonic()
            try:
                do_scan = boot or (t - last_scan >= PUMP_SCAN_INTERVAL)
                do_poll = boot or do_scan or (t - last_poll >= PUMP_POLL_INTERVAL)
                if do_scan:
                    self.catalog()
                    self.scan()
                    if boot:
                        self.scanned.set()
                    last_scan = t
                if do_poll:
                    self.read_files(boot)
                if boot:
                    self.restore_pending()
                self.save_pending()
                self.drain_idle_queues()
                self.flush_pending_archives()
                if do_poll:
                    with self.lock:
                        busy = [sid for sid, s in self.sessions.items() if s.busy or s.dirty or s.tail]
                    for sid in busy:  # files an agent puts in its artifacts folder show while it works
                        self.scan_session_artifacts(sid)
                with self.lock:
                    pending_dispatches, notify_list_changed = self.process_notifications(boot=boot, now_mono=t)
                    for s in list(self.sessions.values()):
                        if s.archived and not s.snapshot:
                            continue
                        need_periodic = do_scan and bool(s.snapshot) and (
                            s.busy != s._last_working or self.members_of(s.id)
                        )
                        if s.dirty or s.tail or s.pending or need_periodic:
                            s.flush(quiet=boot)  # at boot no client holds anything to bring up to date
                        if s.tail or s.dirty:
                            has_active_tail = True
                    if do_poll or notify_list_changed:
                        self._emit_list_locked(quiet=boot)
                    if do_poll:
                        self.emit_swarms(quiet=boot)
                        self.emit_artifacts(quiet=boot)
                        last_poll = t
                if pending_dispatches:
                    self._dispatch_apns(pending_dispatches)
                if boot or (t - last_cleanup >= 3600):
                    cleanup_uploads()
                    last_cleanup = t
                if t - last_telemetry >= TELEMETRY.FLUSH_INTERVAL:
                    TELEMETRY.flush()
                    last_telemetry = t
                boot = False
            except Exception:
                log("pump failed", traceback.format_exc())
            next_due = self.next_notify_wait()
            if has_active_tail:
                time.sleep(PUMP_FAST_INTERVAL)
            elif next_due is not None:
                self._wake.wait(max(0.02, min(PUMP_IDLE_INTERVAL, next_due)))
                self._wake.clear()
            else:
                self._wake.wait(PUMP_IDLE_INTERVAL)
                self._wake.clear()

    def save_pending(self):
        """Write down the messages sent from here that the engine's file does not hold yet. The runner restarts on
        every deploy while agy and Claude Code keep running: a steer agy had not taken in yet vanished from the app
        until agy wrote it, and a message queued behind a turn was never sent (2026-12-03)."""
        with self.lock:
            out = {}
            for s in self.sessions.values():
                in_q = {id(q) for q in s.queue}
                keep = []
                for p in s.pending:
                    if p.get("kind") != "user":
                        continue
                    d = {k: v for k, v in p.items() if k != "restored"}
                    if id(p) in in_q:
                        d["_queue"] = s.sent.get(p["id"])
                    keep.append(d)
                if keep:
                    out[s.id] = keep
        blob = json.dumps(out, ensure_ascii=False, sort_keys=True)
        if blob == self._pending_saved:
            return
        try:
            _atomic_write_json(os.path.join(STATE, "pending.json"), out, ensure_ascii=False)
            self._pending_saved = blob
        except OSError as e:
            log("pending save failed", e)

    def restore_pending(self):
        """Bring back what `save_pending` wrote before the restart: shown until the engine's file holds it, and a
        queued message goes out once the turn ahead of it ends."""
        try:
            with open(os.path.join(STATE, "pending.json")) as f:
                data = json.load(f)
        except (OSError, ValueError):
            return
        with self.lock:
            for sid, items in data.items():
                s = self.sessions.get(sid)
                if s is None:
                    continue
                for d in items:
                    prompt = d.pop("_queue", None) if "_queue" in d else False
                    if prompt is False and s.user_steps > d.get("base", -1):
                        continue  # the file holds it now
                    if any(p.get("id") == d.get("id") for p in s.pending):
                        continue
                    if prompt is None:
                        continue  # queued, but what to send is gone
                    d["restored"] = True
                    if prompt is not False:
                        s.sent[d["id"]] = prompt
                        s.queue.append(d)
                    s.pending.append(d)
                    with contextlib.suppress(ValueError):
                        self.live_seq = max(self.live_seq, int(str(d.get("id", ""))[4:]))
                    s.dirty = True

    def agy_account_of(self, sid):
        """The Antigravity account a conversation runs on: a worker's coordinator's (they share one agy
        process), else its own, else the default account. Never silently downgrades a stored non-default
        account when agy-accounts.json is missing or incomplete."""
        with self.lock:
            s = self.sessions.get(sid) if sid else None
            seen = set()
            while s is not None and s.id not in seen:
                seen.add(s.id)
                coord = self.swarm_of.get(s.id) or s.meta.get("parent")
                parent = self.sessions.get(coord) if coord and coord != s.id else None
                if parent is None:
                    break
                s = parent
            top = s.id if s is not None else sid
            aid = (self.agy.get(top) or {}).get("account")
        return aid or AGY_DEFAULT

    def acp_key(self, sid, cwd=None):
        """Which agy process serves a conversation: its folder and its account."""
        return AcpPool.key(self.acp_folder(sid, cwd), self.agy_account_of(sid))

    def set_agy_account(self, sid, account):
        """Remember the account an Antigravity conversation runs on (preserving host staleness metadata)."""
        hit = agyaccount.find(account)
        if hit is None:
            if account:
                raise AcpError("Antigravity 账号 %s 未在当前机器配置" % account)
            aid = AGY_DEFAULT
        else:
            aid = hit["id"]
        with self.lock:
            entry = dict(self.agy.get(sid) or {})
            if aid == AGY_DEFAULT:
                if "account" not in entry:
                    return aid
                entry.pop("account", None)
                if entry:
                    self.agy[sid] = entry
                else:
                    self.agy.pop(sid, None)
            else:
                if entry.get("account") == aid:
                    return aid
                entry["account"] = aid
                self.agy[sid] = entry
            _atomic_write_json(AGY_SESSIONS, self.agy)
        return aid

    def mark_agy_host_stale(self, sid, host_pid):
        """Record that `host_pid` previously held `sid` in RAM and must be restarted before loading `sid` again."""
        if not sid or not host_pid:
            return
        with self.lock:
            entry = dict(self.agy.get(sid) or {})
            stale = list(entry.get("stale_hosts") or [])
            if host_pid not in stale:
                stale.append(host_pid)
                entry["stale_hosts"] = stale[-16:]
                self.agy[sid] = entry
                _atomic_write_json(AGY_SESSIONS, self.agy)
        for a in ACP.procs():
            if getattr(a, "host_pid", None) == host_pid:
                with a.lock:
                    stale_set = getattr(a, "stale_sessions", None)
                    if stale_set is not None:
                        stale_set.add(sid)

    def record_agy_host(self, sid, acp):
        """Record which agyhost process now owns `sid`, invalidating any different previous host."""
        host_pid = getattr(acp, "host_pid", None)
        if not sid or not host_pid:
            return
        prev_pid = None
        with self.lock:
            entry = dict(self.agy.get(sid) or {})
            prev_pid = entry.get("last_host")
            changed = prev_pid != host_pid
            stale = list(entry.get("stale_hosts") or [])
            if prev_pid and prev_pid != host_pid and prev_pid not in stale:
                stale.append(prev_pid)
                stale = stale[-16:]
                changed = True
            if host_pid in stale:
                stale = [p for p in stale if p != host_pid]
                changed = True
            if changed:
                entry["last_host"] = host_pid
                if stale:
                    entry["stale_hosts"] = stale
                else:
                    entry.pop("stale_hosts", None)
                self.agy[sid] = entry
                _atomic_write_json(AGY_SESSIONS, self.agy)
        with acp.lock:
            touched = getattr(acp, "touched_sessions", None)
            if touched is not None:
                touched.add(sid)
            stale_set = getattr(acp, "stale_sessions", None)
            if stale_set is not None:
                stale_set.discard(sid)
        if prev_pid and prev_pid != host_pid:
            for a in ACP.procs():
                if getattr(a, "host_pid", None) == prev_pid:
                    with a.lock:
                        stale_set = getattr(a, "stale_sessions", None)
                        if stale_set is not None:
                            stale_set.add(sid)

    def leave_agy_host(self, s, acp, why):
        """`s` leaves the agy process `acp` (another account, an import over it). Crons and timers it set there with
        `schedule` survive session/close: mark the process so the reaper restarts it once it is quiet. Returns what
        was armed in it."""
        if s is None or acp is None:
            return []
        armed = armed_schedules(getattr(s, "db_items", None) or [], getattr(acp, "started", 0) or 0, now())
        if armed:
            with acp.lock:
                acp.departed.add(s.id)
            log("agy conversation left its host with schedules armed", s.id, why, acp.account, len(armed))
        return armed

    def departed_crons(self, acp):
        """Conversations with crons or timers armed in `acp` that no longer belong there: marked when they left, or
        archived while it held them."""
        with acp.lock:
            out = set(getattr(acp, "departed", None) or ())
            held = set(getattr(acp, "touched_sessions", None) or ()) | set(getattr(acp, "adopted", None) or {})
        t = now()
        for sid in held - out:
            s = self.sessions.get(sid)
            if s is not None and s.archived and armed_schedules(s.db_items or [], getattr(acp, "started", 0) or 0, t):
                out.add(sid)
        return out

    def agy_host_is_stale(self, sid, acp):
        """True if `acp` may hold an older in-memory trajectory for `sid` than what another host wrote to SQLite."""
        if not sid or acp is None:
            return False
        host_pid = getattr(acp, "host_pid", None)
        with acp.lock:
            stale_set = getattr(acp, "stale_sessions", None) or ()
            if sid in stale_set:
                return True
            touched = sid in (getattr(acp, "touched_sessions", None) or ()) or sid in (getattr(acp, "adopted", None) or {})
        with self.lock:
            entry = dict(self.agy.get(sid) or {})
        stale_hosts = entry.get("stale_hosts") or ()
        if host_pid and host_pid in stale_hosts:
            return True
        last_host = entry.get("last_host")
        if last_host and host_pid and last_host != host_pid:
            if touched:
                return True
            db_path = os.path.join(DIRS["cli"], "conversations", sid + ".db")
            started = getattr(acp, "started", 0.0) or 0.0
            if getattr(acp, "_adopted", False) and started and os.path.isfile(db_path):
                with contextlib.suppress(OSError):
                    if os.path.getmtime(db_path) > started:
                        return True
        return False

    def _acp_other_in_turn(self, sid, acp):
        k = AcpPool.key(acp.cwd, acp.account)
        with self.lock:
            others = [s for s in self.sessions.values() if s.id != sid and s.source == "cli"]
            busy = [s for s in others if self._in_turn(s)]
        return any(self.acp_key(s.id) == k for s in busy)

    def _ensure_fresh_agy_host(self, s, acp):
        """Before loading an Antigravity conversation into `acp`, restart `acp` if it could hold a stale RAM
        cache of `s.id` from before another account/folder host wrote to SQLite. Fail closed if busy."""
        ready_ev = getattr(acp, "ready", None)
        if ready_ev is not None:
            ready_ev.wait(timeout=30)
        if not self.agy_host_is_stale(s.id, acp):
            return acp
        deadline = time.monotonic() + 60
        while self._acp_other_in_turn(s.id, acp) and time.monotonic() < deadline:
            time.sleep(1)
        if self._acp_other_in_turn(s.id, acp):
            # Not a failure: the board backs off and sends the turn again once the host is free.
            raise Busy("目标账号进程正忙，无法安全重载该对话，请稍后再试")
        old_gen = getattr(acp, "generation", 0)
        old_pid = getattr(acp, "host_pid", None)
        log("restarting stale agy host before loading", s.id, acp.account, acp.cwd, "old_pid", old_pid)
        acp.restart()
        wait_until = time.monotonic() + 45
        while time.monotonic() < wait_until:
            if (getattr(acp, "ready", None) is not None and acp.ready.is_set()
                    and getattr(acp, "generation", 0) > old_gen
                    and (not old_pid or getattr(acp, "host_pid", None) != old_pid)):
                with acp.lock:
                    acp.adopted.pop(s.id, None)
                return acp
            time.sleep(0.25)
        raise AcpError("重启目标账号进程超时，拒绝使用旧缓存续写")

    def acp_folder(self, sid, cwd=None):
        """The folder whose agy process serves a conversation: a board conversation (including a
        spawned worker with its own worktree cwd) uses its own folder; only legacy native agy
        swarm subagents without their own board identity follow their coordinator's folder."""
        with self.lock:
            s = self.sessions.get(sid) if sid else None
            if s is None:
                return cwd or HOME
            own_cwd = s.cwd or s.meta.get("cwd")
            if own_cwd and (sid in self.board or sid in self.spawned_workers):
                folder = own_cwd
            else:
                seen = set()
                while s.id not in seen:
                    seen.add(s.id)
                    coord = self.swarm_of.get(s.id) or s.meta.get("parent")
                    parent = self.sessions.get(coord) if coord and coord != s.id else None
                    if parent is None:
                        break
                    s = parent
                folder = s.cwd or s.meta.get("cwd") or cwd or HOME
        # A folder that is gone (an Antigravity conversation keeps the ~/Projects/... it started in, and a disk rebuilt
        # from R2 brings it back): served with the ~/workspace conversations, where it loads, not by a host of its own.
        return folder if os.path.isdir(_expand_home(folder)) else DEFAULT_WORKSPACE

    def is_claude(self, sid):
        return bool(sid) and sid in self.claude

    def _save_board_sessions(self):
        _atomic_write_json(BOARD_SESSIONS, {"agents": self.board, "names": self.board_names,
                                            "labels": self.board_labels, "wakes": self.board_wakes,
                                            "wake_titles": self.board_wake_titles})

    def mark_board(self, sid, name):
        """A conversation that is a board agent's, `name` on the board."""
        if name and self.board.get(sid) != name:
            with self.lock:
                self.board[sid] = name
                self._save_board_sessions()

    def board_state(self):
        """Board conversations currently working, plus their titles and models, for link.py (`GET /v1/board`).
        Right after a runner-only restart, wait briefly for the initial scan and adopted hosts and read any
        recent unread board session under a surviving host so `hello` reports turns that are still alive."""
        if self._pump_started and not self.scanned.is_set():
            self.scanned.wait(2.0)
        hosts = list(ACP.procs()) + list(CLAUDE.by_account.values())
        for a in hosts:
            if getattr(a, "_adopted", False) and not a.stopped and not a.ready.is_set():
                a.ready.wait(2.0)
        board = [(sid, self.sessions.get(sid)) for sid in list(self.board)]
        for _, s in board:
            if s is None or s.db_stamp is not None or s.source not in ("cli", "claude"):
                continue
            acp = s._host_acp()
            if not (acp and acp.alive() and acp.started):
                continue
            try:
                if os.stat(s.db_path).st_mtime < acp.started - 5.0:
                    continue
            except OSError:
                continue
            try:
                if isinstance(s, ClaudeSession):
                    with self.lock:
                        s.read_db()
                else:
                    plan = s.load_db()
                    if plan is not None:
                        with self.lock:
                            s.apply_db(plan)
            except Exception:
                pass
        adopted_active = set()
        for a in hosts:
            if a.alive():
                ap = getattr(a, "active_prompts", None)
                if isinstance(ap, dict):
                    adopted_active.update(ap.keys())
        return {
            "working": [sid for sid, s in board if getattr(s, "busy", False) or (s is None and sid in adopted_active)],
            "titles": {sid: s.mine.get("title") or s.meta.get("title") for sid, s in board
                       if s and (s.mine.get("title") or s.meta.get("title"))},
            # The model each conversation is on, which link.py keeps swarmd's in step with.
            "models": {sid: s.model for sid, s in board
                       if s and s.source in ("claude", "cli") and s.model and not s.loading},
        }

    def whose(self, conversation_id=None, tool_use_id=None):
        """swarmd asks whose call reached the agentix plugin's MCP server: a conversation here, by its id (Antigravity
        names it) or by the tool call (Claude Code names only that). Its folder, engine, model and board name, if any."""
        sid = conversation_id if valid_sid(conversation_id) else claude_session_of(tool_use_id) if tool_use_id else None
        s = self.sessions.get(sid) if sid else None
        agent = None if str(self.board.get(sid) or "http").startswith("http") else self.board[sid]
        if agent and (self.board_names.get(agent, sid) != sid or (s and s.archived)):
            # The agent moved on to another conversation (app-bugs#155): the old one is no longer it.
            agent = None
        if not s and sid and tool_use_id:
            # A conversation just started whose transcript the scan has not taken in yet: its id is enough for the board.
            aid = (self.claude.get(sid) or {}).get("account") or "claude-code"
            return {"session_id": sid, "engine": aid, "agent": agent}
        if not s:
            return {}
        eng = getattr(s, "account", "claude-code") if s.source == "claude" else self.agy_account_of(sid)
        return {"session_id": sid, "cwd": board_cwd(s.effective_cwd or s.cwd), "engine": eng,
                "model": s.model or "", "agent": agent}

    def board_directory(self, body):
        """Every board agent's conversation, display name, and earliest scheduled wake, from swarmd
        (on hello and when any changes): an @name an agent writes links to that agent wherever it is,
        and an upcoming wake shows beside the resting avatar."""
        agents = body.get("agents") or {}
        names = {n: a["session"] for n, a in agents.items() if isinstance(a, dict) and a.get("session")}
        labels = {n: a["label"] for n, a in agents.items() if isinstance(a, dict) and a.get("label")}
        wakes = {a["session"]: float(a["wake"]) for a in agents.values()
                 if isinstance(a, dict) and a.get("session") and isinstance(a.get("wake"), (int, float))}
        wake_titles = {a["session"]: str(a["wake_title"]).strip() for a in agents.values()
                       if isinstance(a, dict) and a.get("session") and isinstance(a.get("wake_title"), str) and a["wake_title"].strip()}
        if (names == self.board_names and labels == self.board_labels
                and wakes == self.board_wakes and wake_titles == self.board_wake_titles):
            return
        changed_wakes = {sid for sid in set(self.board_wakes) | set(wakes) | set(self.board_wake_titles) | set(wake_titles)
                         if self.board_wakes.get(sid) != wakes.get(sid) or self.board_wake_titles.get(sid) != wake_titles.get(sid)}
        with self.lock:
            self._carry_looks_locked(names)
            self.board_names, self.board_labels, self.board_wakes = names, labels, wakes
            self.board_wake_titles = wake_titles
            self._save_board_sessions()
            list_dirty = False
            for sid in changed_wakes:
                s = self.sessions.get(sid)
                if s:
                    s.dirty = True
                    list_dirty = True
            if list_dirty:
                self._emit_list_locked()
        if changed_wakes:
            self.wake()

    def _carry_looks_locked(self, names):
        """An agent's mark belongs to the agent, not to one conversation: when a board agent moves to a new
        conversation (a restart, another engine), the shape, face and color picked by hand go with it.
        The automatic parts need nothing, the app draws them from the agent's name."""
        orgs, changed = self.org["sessions"], False
        for name, new in names.items():
            old = self.board_names.get(name)
            if not old or old == new:
                continue
            picks = {k: v for k, v in (orgs.get(old) or {}).items() if k in ("shape", "face", "color") and v}
            mine = orgs.setdefault(new, {})
            for k, v in picks.items():
                if not mine.get(k):
                    mine[k] = v
                    changed = True
                    if self.sessions.get(new):
                        self.sessions[new].dirty = True
        if changed:
            self.save_org()
            self._emit_list_locked()

    def _load_groups(self):
        try:
            with open(GROUPS, encoding="utf-8") as f:
                saved = json.load(f)
        except (OSError, ValueError):
            return
        if not isinstance(saved, dict):
            return
        for body in saved.values():
            if isinstance(body, dict) and valid_sid(body.get("session")):
                try:
                    self.show_group(body, persist=False)
                except ValueError:
                    pass

    def show_group(self, body, persist=True):
        """A board agent's group as swarmd sends it (link.py relays it): applied directly to memory and
        persisted to GROUPS so the lead's conversation shows its members and board without disk polling."""
        sid = body.get("session")
        if not valid_sid(sid):
            raise ValueError("no such conversation")
        new_members = {}
        names = {body["name"]: sid} if body.get("name") else {}
        for m in body.get("members") or []:
            if not isinstance(m, dict) or not m.get("name"):
                continue
            # `title` names the member's conversation in the app (Session.title): its board name, else its brief title,
            # the same order as the app's `Member.label`.
            brief = m.get("brief_title") or m.get("title") or None
            new_members[m["name"]] = {
                "conversation_id": m.get("session"),
                "role": m.get("role") or "worker",
                "model": m.get("model"),
                "archived": bool(m.get("archived")),
                "title": m.get("display_name") or brief,
                "brief_title": brief,
                "display_name": m.get("display_name") or None,
                "under": m.get("parent") or None,
                "pinned": m.get("pinned") or None,
            }
            if m.get("session"):
                names[m["name"]] = m["session"]
        board = []
        for entry in body.get("posts") or []:
            if isinstance(entry, dict):
                p = dict(entry)
                if not p.get("channel"):
                    p["channel"] = "main"
                board.append(p)
        board_snaps = [json.dumps(p, ensure_ascii=False, sort_keys=True) for p in board]
        last_posts = {}
        for p in board:
            if p.get("agent") and not isinstance(p.get("control"), dict):
                last_posts[p["agent"]] = dict(p, text=clip(str(p.get("text") or ""), MEMBER_POST_PREVIEW_MAX))
        channels = self._channel_registry(board)
        archived_convs = [m.get("session") for m in body.get("members") or [] if isinstance(m, dict) and m.get("archived") and m.get("session")]
        with self.lock:
            if any(self.board_names.get(k) != v for k, v in names.items()):
                self._carry_looks_locked(names)
                self.board_names.update(names)
                if persist:
                    self._save_board_sessions()
            frames, frame_paths = self._extract_frames(sid, "cli", new_members, board)
            sw = self.swarms.setdefault(sid, {
                "source": "cli",
                "members": {}, "board": [], "board_snaps": [], "board_snaps_ver": None,
                "board_ver": 0, "last_posts": {},
                "title": None, "coordinator_model": None,
                "channels": [{"name": "main", "topic": "", "archived": False, "createdBy": ""}],
                "frames": [], "frame_paths": {},
            })
            old_title = sw["title"]
            old_members = sw["members"]
            old_coord_model = sw.get("coordinator_model")
            old_models_by_cid = {
                m.get("conversation_id"): resolve_model_id(_member_raw_model(m))
                for m in old_members.values() if m.get("conversation_id")
            }
            old_cids = set(old_models_by_cid)
            new_title = body.get("title") or old_title
            new_coord_model = body.get("model") or None
            new_models_by_cid = {
                m.get("conversation_id"): resolve_model_id(_member_raw_model(m))
                for m in new_members.values() if valid_sid(m.get("conversation_id")) and m.get("conversation_id") != sid
            }
            new_cids = set(new_models_by_cid)
            sw["title"] = new_title
            sw["coordinator_model"] = new_coord_model
            sw["members"] = new_members
            for cid in new_cids:
                self.swarm_of[cid] = sid
                self.spawned_workers.pop(cid, None)
            for cid in old_cids - new_cids:
                if self.swarm_of.get(cid) == sid and cid not in self.spawned_workers:
                    self.swarm_of.pop(cid, None)
            if new_coord_model != old_coord_model:
                cs = self.sessions.get(sid)
                if cs is not None:
                    old_cm = resolve_model_id(old_coord_model, cs.models)
                    new_cm = resolve_model_id(new_coord_model, cs.models)
                    if new_cm and old_cm and cs.model == old_cm:
                        cs.model = new_cm
                    cs.dirty = True
            for cid, new_m in new_models_by_cid.items():
                old_m = old_models_by_cid.get(cid)
                if new_m and old_m and new_m != old_m:
                    ws = self.sessions.get(cid)
                    if ws is not None and ws.model == old_m:
                        ws.model = new_m
            if new_title != old_title or new_members != old_members or new_coord_model != old_coord_model:
                for conv in ({sid} | old_cids | new_cids):
                    s = self.sessions.get(conv)
                    if s is not None:
                        s.dirty = True
            if board_snaps != sw["board_snaps"] or sw["board_snaps_ver"] is None:
                self._board_seq += 1
                sw["board_ver"] = self._board_seq
                sw["board"] = board
                sw["board_snaps"] = board_snaps
                sw["board_snaps_ver"] = (sw["board_ver"], id(board), len(board))
                sw["last_posts"] = last_posts
                sw["channels"] = channels
            sw["frames"] = frames
            sw["frame_paths"] = frame_paths
            if archived_convs and persist:
                org_dirty = False
                for conv in archived_convs:
                    mine = self.org["sessions"].get(conv)
                    if mine and mine.get("pinned"):
                        s = self.sessions.get(conv)
                        if s and s.meta.get("pinned"):
                            mine["pinned"] = False
                        else:
                            mine.pop("pinned", None)
                        org_dirty = True
                if org_dirty:
                    self.save_org()
                    if sid in self.sessions:
                        self.sessions[sid].dirty = True
                    self._emit_list_locked()
            body_changed = self._group_bodies.get(sid) != body
            self._group_bodies[sid] = body
            if persist and body_changed:
                _atomic_write_json(GROUPS, self._group_bodies, ensure_ascii=False)
        if persist:
            self.wake()

    def show_progress(self, body):
        """A board agent's progress as swarmd sends it: kept by conversation, and sent on to the app."""
        sid = body.get("session")
        if not valid_sid(sid) or not isinstance(body.get("progress"), dict):
            raise ValueError("no such conversation")
        with self.lock:
            if self.progress.get(sid) == body["progress"]:
                return
            self.progress[sid] = body["progress"]
            _atomic_write_json(PROGRESS, self.progress, ensure_ascii=False)
        EVENTS.emit("progress", session=sid, progress=body["progress"])

    def acp_of(self, s):
        """The ACP process that drives a conversation."""
        return CLAUDE.get(getattr(s, "account", None)) if s.source == "claude" else ACP.for_session(s.id)

    def rpc(self, s):
        """Where a conversation's calls go: its Claude account process, or the agy pool (which routes by id)."""
        return CLAUDE.get(getattr(s, "account", None)) if s.source == "claude" else ACP

    # A conversation a host has loaded stays in that process: agy keeps every one it ever loaded in memory (the
    # Antigravity host serving ~/Projects/work held 28 and 3.4 GB after three days) and claude-agent-acp keeps a
    # `claude` process for each (45 of them, 4.8 GB, 2026-12-03). The whole-process reap only stops a host when
    # every conversation in it is idle, which with a dozen agents at work is never. So each conversation idle for
    # RELEASE_IDLE is closed on its own (`session/close`) and picked up again on its next prompt (`session/resume`
    # for Claude, `session/load` for agy), unless something lives in the process meanwhile: a turn, queued
    # messages, a question, background tasks or subagents, an agy schedule or a Claude Code cron.
    RELEASE_IDLE = 15 * 60

    def releasable(self, s, t):
        if s.source not in ("cli", "claude") or getattr(s, "releasing", False) or s.loading:
            return False
        if self._in_turn(s) or s.working or s.pending or s.question or s.id in self.archive_pending:
            return False
        if t - (s.updated or 0) < self.RELEASE_IDLE or t - (getattr(s, "used", 0) or 0) < self.RELEASE_IDLE:
            return False
        if s.background_tasks or s.subagents_live:
            return False
        if s.source == "cli":
            acp = s._host_acp()
            if (s.alarm_due or 0) > t or armed_schedules(s.db_items, acp.started if acp else 0, t):
                return False
        elif claude_cron_armed(s.items()):
            return False
        return True

    def release_idle(self):
        """Close every conversation idle for RELEASE_IDLE in the host that holds it. Returns how many."""
        t = now()
        closed = 0
        for s in list(self.sessions.values()):
            acp = s._host_acp() if s.source in ("cli", "claude") else None
            if acp is None or acp.stopped or not acp.ready.is_set():
                continue
            with acp.lock:
                adopted = s.id in acp.adopted
            with self.lock:
                if not (s.loaded or adopted) or not self.releasable(s, t):
                    continue
                s.releasing = True
            try:
                acp.call("session/close", {"sessionId": s.id}, timeout=20)
                with acp.lock:
                    acp.adopted.pop(s.id, None)
                with self.lock:
                    s.loaded = False
                closed += 1
            except (AcpError, OSError) as e:
                log("session/close failed", s.id, e)
            finally:
                s.releasing = False
        if closed:
            log("released", closed, "idle conversations")
            TELEMETRY.record("acp_release", conversations=closed)
        return closed

    def _release_loop(self):
        while True:
            time.sleep(60)
            try:
                self.release_idle()
            except Exception:
                log("release failed", traceback.format_exc())

    def claude_idle(self, seconds, account=None):
        for s in list(self.sessions.values()):
            if s.source != "claude":
                continue
            if account and getattr(s, "account", "claude-code") != account:
                continue
            if s.working or s.pending or s.question or now() - (s.updated or 0) < seconds:
                return False
        return True

    def folder_idle(self, folder, seconds):
        """No conversation of that agy process (one folder, one account) is at work, has queued messages
        or a question, or changed in the last `seconds`."""
        k = AcpPool.key(folder)
        for s in list(self.sessions.values()):
            if s.source != "cli" or self.acp_key(s.id) != k:
                continue
            if s.working or s.pending or s.question or now() - (s.updated or 0) < seconds:
                return False
        return True

    def _folder_sessions(self, folder):
        k = AcpPool.key(folder)
        return [s for s in list(self.sessions.values())
                if s.source == "cli" and self.acp_key(s.id) == k]

    def folder_quiet(self, folder, since, schedules=True):
        """Nothing lives in that folder's agy process: no conversation of it at work, queued, asking, waiting on
        background tasks or subagents, being loaded or closed, prompted in the last minute, or (`schedules`) with a
        schedule armed."""
        t = now()
        for s in self._folder_sessions(folder):
            if self._in_turn(s) or s.working or s.pending or s.question or s.loading or getattr(s, "releasing", False):
                return False
            if t - (getattr(s, "used", 0) or 0) < 60 or s.background_tasks or s.subagents_live:
                return False
            if schedules and ((s.alarm_due or 0) > t or armed_schedules(s.db_items, since or 0, t)):
                return False
        return True

    def folder_armed(self, folder, since):
        """Some conversation of that folder's process has a cron or timer armed in it."""
        return any(armed_schedules(s.db_items, since, now()) for s in self._folder_sessions(folder))

    def rearm_later(self, acp, since):
        """agy went away under conversations with crons or timers armed (a kill, a crash, a new binary): once the
        folder's next process is up, tell each of them, so the agent sets them again now rather than whenever
        something next wakes it (a patrol cron would not)."""
        at = now()
        # An archived conversation is done with: its crons stay off.
        lost = {s.id: armed_schedules(s.db_items, since, at, ended=True)
                for s in self._folder_sessions(AcpPool.key(acp.cwd, acp.account)) if not s.archived}
        lost = {sid: v for sid, v in lost.items() if v}
        if not lost:
            return
        log("agy acp exited with schedules armed in", len(lost), "conversations", acp.cwd)
        TELEMETRY.record("agy_rearm", conversations=len(lost), schedules=sum(len(v) for v in lost.values()))

        def run():
            if not acp.ready.wait(600):  # _run cleared it and starts the folder's next process
                log("agy not back, schedules not re-armed", acp.cwd)
                return
            for sid, armed in lost.items():
                s = self.sessions.get(sid)
                if s is None:
                    continue
                lines = []
                for args, left in armed:
                    when = "" if left is None else "（还剩约 %d 分钟）" % max(1, round(left / 60))
                    lines.append("- schedule %s%s" % (args[:800], when))
                text = (RUNNER_NOTE + "agy 在 %s 重启，你设的定时任务都停了。还需要的请现在重新设上（按剩余时间；"
                        "已经取消或不再需要的跳过）。看板上的 agent 用 post(to=[你自己], at=...) 设服务端唤醒，不要用 schedule："
                        "它留在 agy 进程里，换账号或交接时会变成僵尸定时器，并发写同一个对话：\n%s"
                        % (time.strftime("%H:%M", time.localtime(at)), "\n".join(lines)))
                try:
                    self.send(s, text, by="runner")
                except Exception as e:
                    log("re-arm notice failed", sid, e)

        threading.Thread(target=run, daemon=True).start()

    def on_adopted_prompt_done(self, sid, error=None):
        """An in-flight session/prompt inherited from a previous runner finished in agyhost."""
        with self.lock:
            s = self.sessions.get(sid)
            if s is not None:
                if error and not (s.stopped_at > s.last_send):
                    msg = error.get("message") if isinstance(error, dict) else str(error)
                    if msg and str(msg).strip().lower() != "cancelled":
                        self.live_seq += 1
                        s.pending.append({"id": "live%d" % self.live_seq, "ord": 2100000000 + self.live_seq,
                                          "kind": "error", "text": str(msg), "ts": now(), "live": True,
                                          "base": s.user_steps, "planner_base": s.planner_done})
                s.dirty = True
        self.wake()

    def on_acp_exit(self, acp):
        """A folder's agy process went away: its conversations must be loaded again before use."""
        k = AcpPool.key(acp.cwd, acp.account)
        with self.lock:
            if acp.kind == "claude":
                aid = acp.account or "claude-code"
                mine = {sid for sid in self.sessions
                        if self.sessions[sid].source == "claude"
                        and getattr(self.sessions[sid], "account", "claude-code") == aid}
            else:
                mine = {sid for sid in self.sessions if self.sessions[sid].source == "cli"}
                mine = {sid for sid in mine if self.acp_key(sid) == k}
        with self.lock:
            for rid, slot in list(self.requests.items()):
                if slot.get("session") in mine:
                    slot["answer"] = None
                    slot["event"].set()
                    self.requests.pop(rid, None)
            for sid in mine:
                s = self.sessions.get(sid)
                if not s:
                    continue
                s.loaded = False
                s.loaded_at = 0.0
                s.replay_until = 0.0
                s.replay_confirmed = False
                s.turn = False
                s.running = False
                s.question = None
                s._bg_cleared_at = max(s._bg_cleared_at, now())
                if isinstance(s, ClaudeSession):
                    s._bg_tasks.clear()
                    for a in s._agents.values():
                        a["live"] = False
                s.dirty = True
            models = self.models
        EVENTS.emit("reset", boot=EVENTS.boot, **({"models": models} if models else {}))

    # agy -----------------------------------------------------------------------------------

    def _wanted_claude_model(self, s):
        """The model a Claude conversation should run on when loaded or resumed."""
        for raw in (getattr(s, "pending_model", None),
                    s.model,
                    (self.claude.get(s.id) or {}).get("model"),
                    self.member_model(s.id),
                    s.mine.get("model")):
            if raw and claude_split_model(raw)[0] != "default":
                return raw
        return None

    def _remember_claude_model_locked(self, s, model):
        if s.source != "claude" or not model or claude_split_model(model)[0] == "default":
            return
        entry = self.claude.get(s.id)
        if not isinstance(entry, dict) or entry.get("model") == model:
            return
        self.claude[s.id] = dict(entry, model=model)
        _atomic_write_json(CLAUDE_SESSIONS, self.claude)

    def _remember_claude_model(self, s, model):
        with self.lock:
            self._remember_claude_model_locked(s, model)

    def ensure_loaded(self, s):
        """Attach the running agy process to a conversation so it can be prompted."""
        if s.source not in ("cli", "claude"):
            raise ReadOnly()
        s.used = now()
        for _ in range(250):  # a session/close in flight: load it again after it
            if not getattr(s, "releasing", False):
                break
            time.sleep(0.1)
        with self.lock:
            if s.loaded:
                return
            mine = not s.loading
            s.loading = True
        if mine:
            loaded_ok = adopted = False
            # Heal a missing ~/worktrees/<agent>/<repo> BEFORE choosing/starting the ACP host so
            # both Antigravity (folder-scoped host + SQLite cwd) and Claude Code (session/resume)
            # transparently find the exact original worktree path.
            healed_cwd = None
            raw_load_cwd = s.effective_cwd or DEFAULT_WORKSPACE
            if _is_worktree_cwd(raw_load_cwd):
                try:
                    healed_cwd = ensure_session_worktree(raw_load_cwd, agent=self.board.get(s.id))
                except Exception as e:
                    log("worktree heal on load failed", s.id, e)
            acp = self.acp_of(s)
            try:
                if s.source != "claude":
                    acp = self._ensure_fresh_agy_host(s, acp)
                want = self._wanted_claude_model(s) if s.source == "claude" else None
                # Loaded by agy before this runner started (it outlives the runner): loading again
                # would replay its history into a conversation that may be at work.
                result = acp.take_adopted(s.id)
                adopted = result is not None
                if not adopted:
                    mcp = claude_mcp_servers() if s.source == "claude" else []
                    load_cwd = healed_cwd or raw_load_cwd
                    if not os.path.isdir(load_cwd):
                        os.makedirs(DEFAULT_WORKSPACE, exist_ok=True)
                        load_cwd = DEFAULT_WORKSPACE
                    params = {"sessionId": s.id, "cwd": load_cwd, "mcpServers": mcp}
                    # Claude: resume picks the conversation up without replaying it (the file has it all).
                    method = "session/resume" if s.source == "claude" else "session/load"
                    if s.source == "claude":
                        params["configOptions"] = claude_config_options(want)
                        params["_meta"] = CLAUDE_SESSION_META
                    result = self.rpc(s).call(method, params, timeout=180) or {}
                current = self._models(s, result, update_model=(s.source != "claude" or not want))
                if s.source == "claude":
                    s.pending_model = None
                    if want:
                        if current != want:
                            self._apply_claude_model(s, want)
                        s.model = want
                        self._remember_claude_model(s, want)
                    elif s.model:
                        self._remember_claude_model(s, s.model)
                else:
                    # A worker runs on the model its coordinator gave it, but loads with agy's default.
                    member = next((m for m in (self.swarms.get(self.swarm_of.get(s.id)) or {}).get("members", {}).values()
                                   if m.get("conversation_id") == s.id), {})
                    want = resolve_model_id(_member_raw_model(member), s.models)
                    if want and want != s.model:
                        try:
                            ACP.call("session/set_model", {"sessionId": s.id, "modelId": want}, timeout=60)
                            s.model = want
                        except AcpError as e:
                            log("set_model failed", s.id, e)
                loaded_ok = True
                if s.source != "claude":
                    self.record_agy_host(s.id, acp)
            finally:
                with self.lock:
                    if loaded_ok:
                        s.loaded_in = (getattr(s, "account", "claude-code") if s.source == "claude"
                                       else AcpPool.key(acp.cwd, acp.account))
                        if not adopted:
                            s._bg_cleared_at = max(s._bg_cleared_at, now())
                            if isinstance(s, ClaudeSession):
                                s._bg_tasks.clear()
                                for a in s._agents.values():
                                    a["live"] = False
                        if not adopted and s.source != "claude" and (s.db_items or (s.db_path and os.path.exists(s.db_path))):
                            t_mono = time.monotonic()
                            s.loaded_at = t_mono
                            s.replay_until = max(s.replay_until, t_mono + 0.35)
                            s.replay_confirmed = False
                            s.tail.clear()
                            s.tail_open = False
                    s.loading = False
                    s.dirty = True
        else:
            for _ in range(1800):
                if s.loaded or not s.loading:
                    break
                time.sleep(0.1)
            if not s.loaded:
                raise AcpError("对话没有载入")

    def _models(self, s, result, update_model=True):
        if s.source == "claude":
            listed, current = claude_models(result.get("configOptions"))
            if listed:
                s.models = listed
                if listed != self.claude_models or (current and not self.claude_default):
                    self.claude_models = listed
                    self.claude_default = self.claude_default or current
                    try:
                        _atomic_write_json(CLAUDE_MODELS_CACHE, {"models": listed, "model": self.claude_default})
                    except OSError:
                        pass
            if current and update_model:
                s.model = current
            s.dirty = True
            return current
        models = result.get("models") or {}
        if models.get("availableModels"):
            s.models = [{"id": m.get("modelId"), "name": m.get("name")} for m in models["availableModels"]]
            if s.models != self.models:
                self.models = s.models
                self.default_model = self.default_model or models.get("currentModelId")
                try:
                    with SETTINGS_LOCK:
                        _atomic_write_json(MODELS_CACHE, {"models": self.models, "model": self.default_model})
                except OSError:
                    pass
            s.dirty = True
        if models.get("currentModelId"):
            s.model = models["currentModelId"]
            s.dirty = True

    def on_notify(self, method, params):
        if method != "session/update":
            return
        update = params.get("update") or {}
        kind = update.get("sessionUpdate")
        with self.lock:
            s = self.sessions.get(params.get("sessionId"))
            if s is None or s.loading:
                return  # a replay of what the file already holds
            t_mono = time.monotonic()
            # agy starts an async history-replay goroutine right before returning session/load,
            # emitting user_message_chunk / available_commands_update / session_info_update and
            # thousands of historical agent/thought/tool chunks after s.loading is already False.
            # Scope replay suppression strictly to sessions recently loaded via session/load so
            # session/new or mid-turn session_info_update (e.g. auto-title) never drops live tokens.
            if s.loaded_at and t_mono < s.loaded_at + 10.0:
                if kind == "user_message_chunk":
                    s.replay_confirmed = True
                    s.replay_until = min(s.loaded_at + 10.0, max(s.replay_until, t_mono + 0.35))
                    if s.tail:
                        s.tail.clear()
                        s.tail_open = False
                        s.dirty = True
                    return
                if kind in ("available_commands_update", "session_info_update"):
                    if t_mono < s.loaded_at + 5.0 and (not s.tail or t_mono < s.replay_until):
                        s.replay_until = min(s.loaded_at + 5.0, max(s.replay_until, t_mono + 0.35))
                        if s.tail:
                            s.tail.clear()
                            s.tail_open = False
                            s.dirty = True
                    return
                if s.replay_until and t_mono < s.replay_until:
                    if kind in ("agent_message_chunk", "agent_thought_chunk", "tool_call", "tool_call_update"):
                        # Only slide the deadline forward once a replay marker confirmed an active storm;
                        # an unconfirmed initial grace window must expire promptly so a fast reply is never swallowed.
                        if s.replay_confirmed:
                            s.replay_until = min(s.loaded_at + 5.0, max(s.replay_until, t_mono + 0.2))
                        return
            elif kind in ("user_message_chunk", "available_commands_update", "session_info_update"):
                return
            st = s.stream
            if st is not None:
                t = now()
                st["updates"] += 1
                if st["first"] is None:
                    st["first"] = t
                if kind == "agent_message_chunk" and st["text"] is None:
                    st["text"] = t
                st["gap"] = max(st["gap"], t - (st["last"] or st["start"]))
                st["last"] = t
            if kind in ("agent_message_chunk", "agent_thought_chunk"):
                text = text_of(update.get("content"))
                if text and kind == "agent_message_chunk":
                    self._runaway(s, text)
                elif text:
                    s.chunk("agent" if kind == "agent_message_chunk" else "thought", text)
            elif kind in ("tool_call", "tool_call_update"):
                if s.tail_open:
                    s.dirty = True  # the avatar stops speaking
                s.tail_open = False  # the next text belongs to a new model turn
            elif kind == "current_model_update" and update.get("modelId"):
                s.model = update["modelId"]
                s.dirty = True
            elif kind == "config_option_update" and s.source == "claude":
                # Claude Code switched the model itself (a refused turn retried on the fallback model): the
                # conversation is on it now, and link.py tells swarmd so a board post does not switch it back.
                model = claude_model_after(s.model, update.get("configOptions"))
                if model and model != s.model:
                    s.model = model
                    s.dirty = True
                    self._remember_claude_model_locked(s, model)

    RUNAWAY_WINDOW = 2 * 3600  # two cuts of one conversation within it: its context likely holds such a sample

    def _runaway(self, s, text):
        """Watches a message as it streams (under the lock): a NO_REPLY the model runs on past is cut off at once
        with session/cancel and shows as a plain NO_REPLY; what still streams in before the cancel lands is dropped.
        The cancel ends the turn as `cancelled`, a silent end: nothing is retried or resumed."""
        last = s.tail[-1] if s.tail and s.tail_open else None
        if last is not None and last["kind"] == "agent" and last["group"] == s.tail_group and last.get("cut"):
            return True
        s.chunk("agent", text)
        last = s.tail[-1]
        if last.get("cut") or not no_reply_runaway(last["text"][:600]):
            return True
        head, last["text"], last["cut"] = last["text"], "NO_REPLY", True
        t = now()
        s.runaway_hits = [h for h in getattr(s, "runaway_hits", []) if t - h < self.RUNAWAY_WINDOW] + [t]
        TELEMETRY.record("noreply_runaway", session=s.id, hits=len(s.runaway_hits))
        log("NO_REPLY runaway cut off", s.id, repr(head[:120]))
        if len(s.runaway_hits) >= 2:
            log("WARNING: NO_REPLY ran away %d times in 2 h in %s: its context likely holds a runaway sample, "
                "move the agent to a new conversation" % (len(s.runaway_hits), s.id))
        threading.Thread(target=self._cancel_runaway, args=(s,), daemon=True).start()
        return True

    def _cancel_runaway(self, s):
        try:
            self.rpc(s).notify("session/cancel", {"sessionId": s.id})
        except Exception as e:
            log("runaway cancel failed", s.id, e)

    def on_request(self, method, params):
        if method == "elicitation/create":
            return self.elicit(params)
        if method != "session/request_permission":
            raise Exception("unsupported: " + method)
        options = params.get("options") or []
        allow = [o for o in options if (o.get("kind") or "").startswith("allow")]
        if allow:
            pick = next((o for o in allow if o.get("kind") == "allow_always"), allow[0])
            return {"outcome": {"outcome": "selected", "optionId": pick["optionId"]}}
        call = params.get("toolCall") or {}
        title = call.get("title") or text_of(call.get("content") or []) or "需要你的回答"
        options = [{"id": o.get("optionId"), "name": o.get("name")} for o in options]
        answer = self.ask(params.get("sessionId"), {"title": title, "options": options})
        if not answer or not answer.get("option"):
            return {"outcome": {"outcome": "cancelled"}}
        return {"outcome": {"outcome": "selected", "optionId": answer["option"]}}

    def elicit(self, params):
        """agy's ask_question (and MCP elicitations): a form the user fills in the app."""
        questions = form_questions(params.get("requestedSchema") or {})
        title = params.get("message") or ""
        if len(questions) == 1 and title and (questions[0]["key"].startswith("question_") or questions[0]["title"] == questions[0]["key"]):
            # Claude: a single question travels in the message (AskUserQuestion, and the offer to retry a refused
            # turn on another model, whose one field is a bare `choice`)
            questions[0]["title"] = title
        elif len(questions) == 1 and questions[0]["title"]:
            title = questions[0]["title"]
        answer = self.ask(params.get("sessionId"), {"title": title or "需要你的回答", "options": [],
                                                    "questions": questions, "tool_call": params.get("toolCallId")})
        if answer is None:
            return {"action": "cancel"}
        if answer.get("decline"):
            return {"action": "decline"}
        keys = {q["key"] for q in questions} | {q["other"] for q in questions if q.get("other")}
        content = {k: v for k, v in (answer.get("answers") or {}).items() if k in keys and v not in ("", [], None)}
        return {"action": "accept", "content": content}

    def ask(self, sid, question):
        """Show a question on the conversation and block until the app answers it.

        Returns the answer body, or None when the turn was stopped or agy restarted."""
        rid = uuid.uuid4().hex[:12]
        question["id"] = rid
        slot = {"event": threading.Event(), "answer": None, "session": sid}
        coord_id = None
        dispatch = None
        with self.lock:
            self.requests[rid] = slot
            s = self.get(sid, "cli")
            s.question = question
            s.dirty = True
            coord_id = self.swarm_of.get(sid) or s.meta.get("parent")
            if coord_id and coord_id != sid and coord_id in self.sessions:
                self.sessions[coord_id].dirty = True
            dispatch = self._prepare_question_notify_locked(s, question, rid)
        if dispatch:
            self._dispatch_apns([dispatch])
        TELEMETRY.record("question", session=sid, questions=len(question.get("questions") or []) or 1)
        self.wake()
        slot["event"].wait()
        with self.lock:
            self.requests.pop(rid, None)
            if s.question is question:
                s.question = None
            s.dirty = True
            if coord_id and coord_id != sid and coord_id in self.sessions:
                self.sessions[coord_id].dirty = True
        self.wake()
        return slot["answer"]

    def answer(self, rid, body):
        with self.lock:
            slot = self.requests.get(rid)
        if not slot:
            raise KeyError(rid)
        device_id = body.get("device_id") if isinstance(body, dict) else None
        if isinstance(body, dict) and "option" in body and "answers" not in body and not body.get("decline"):
            body = {"option": body.get("option")}
        slot["answer"] = body if isinstance(body, dict) else {"decline": True}
        slot["event"].set()
        sid = slot.get("session")
        if sid:
            with self.lock:
                s = self.sessions.get(sid)
                coord_id = (self.swarm_of.get(sid) or (s.meta.get("parent") if s else None)) if sid else None
                target = self.sessions.get(coord_id) if (coord_id and coord_id != sid) else s
            if target is not None:
                self.mark_read(target, device_id=device_id, send_clear=True)

    def drop_question(self, s, answer=None):
        """Settle the question a conversation is waiting on: answer it, or (None) cancel it."""
        with self.lock:
            q = s.question
            slot = self.requests.pop(q["id"], None) if q else None
            if not slot:
                return False
            if s.question is q:
                s.question = None
            s.dirty = True
            coord_id = self.swarm_of.get(s.id) or s.meta.get("parent")
            if coord_id and coord_id != s.id and coord_id in self.sessions:
                self.sessions[coord_id].dirty = True
            slot["answer"] = answer
        slot["event"].set()
        self.wake()
        return True

    # sending -------------------------------------------------------------------------------

    def on_board(self, s, engine):
        """A conversation started in the app is a top-level agent on the board, so it can start and reach other agents.
        swarmd is told as soon as it exists, before its first message, so the agentix plugin's hook finds the agent."""
        made = ask_swarmd({"session_id": s.id, "cwd": board_cwd(s.effective_cwd or s.cwd), "engine": engine, "model": s.model or ""})
        if made and made.get("name"):
            self.mark_board(s.id, made["name"])

    def _register_spawned_worker_locked(self, sid, agent=None, swarm=None, worker=False, title=None, pinned=False, ts=None):
        """Record a spawned worker's swarm ownership, display title, and pin before its first turn
        starts, so it never flashes in top-level Recent before swarmd's members.json arrives."""
        t = now() if ts is None else ts
        clean_title = title.strip() if isinstance(title, str) and title.strip() else None
        swarm_id = swarm if valid_sid(swarm) and swarm != sid else None
        org_dirty = False
        if clean_title:
            mine = self.org["sessions"].setdefault(sid, {})
            if not mine.get("title"):
                mine["title"] = clean_title
                org_dirty = True
        if pinned:
            mine = self.org["sessions"].setdefault(sid, {})
            if not mine.get("pinned"):
                mine["pinned"] = t
                org_dirty = True
        if org_dirty:
            self.save_org()
        if worker or swarm_id:
            if swarm_id:
                self.swarm_of[sid] = swarm_id
            self.spawned_workers[sid] = {
                "swarm": swarm_id,
                "name": agent or clean_title or "worker",
                "title": clean_title,
                "ts": t,
            }
            if swarm_id and swarm_id in self.sessions:
                self.sessions[swarm_id].dirty = True
                if pinned:
                    self._emit_list_locked()

    def new_claude_session(self, text, cwd, model=None, attachments=None, agent=None, by=None, engine=None,
                           swarm=None, worker=False, title=None, pinned=False):
        """A new Claude Code conversation on the chosen account (defaults to claude-code)."""
        cwd = os.path.realpath(cwd or HOME)
        aid = claude_account_by_id(engine)["id"]
        want = model or (self.claude_default if self.claude_default and claude_split_model(self.claude_default)[0] != "default" else None)
        result = CLAUDE.get(aid).call("session/new", {"cwd": cwd, "mcpServers": claude_mcp_servers(),
                                                      "configOptions": claude_config_options(want),
                                                      "_meta": CLAUDE_SESSION_META},
                                      timeout=120) or {}
        sid = result["sessionId"]
        self.mark_board(sid, agent)
        t = now()
        with self.lock:
            entry = {"cwd": cwd, "created": t}
            if aid != "claude-code":
                entry["account"] = aid
            if want and claude_split_model(want)[0] != "default":
                entry["model"] = want
            self.claude[sid] = entry
            _atomic_write_json(CLAUDE_SESSIONS, self.claude)
            s = self.sessions[sid] = ClaudeSession(sid, cwd, account=aid, model=want)
            s.loaded = True
            s.updated = t
            self._register_spawned_worker_locked(sid, agent=agent, swarm=swarm, worker=worker, title=title, pinned=pinned, ts=t)
            self._mark_user_activity_locked(s, ts=t)
        current = self._models(s, result, update_model=not want)
        if want and current != want:
            try:
                self.set_model(s, want)
            except AcpError as e:
                log("claude set_model failed", e)
        elif s.model:
            self._remember_claude_model(s, s.model)
        if not agent:
            self.on_board(s, aid)
        if text or attachments:
            self.send(s, text, attachments, by=by)
        return s

    def new_session(self, text, cwd, model=None, attachments=None, engine=None, agent=None, by=None,
                    swarm=None, worker=False, title=None, pinned=False, repo=None):
        """`agent` names the board agent swarmd started this conversation for; without it the conversation becomes a
        top-level agent of its own."""
        cwd = _expand_home(cwd or HOME)  # the app names a folder on another machine as ~/path
        if repo or _is_worktree_cwd(cwd):
            cwd = ensure_session_worktree(cwd, agent=agent, repo=repo)
        if os.path.normpath(cwd) == os.path.normpath(DEFAULT_WORKSPACE):
            os.makedirs(cwd, exist_ok=True)
        # A folder that is not there: agy cannot start in it, and its pool tried again every 3 seconds
        # until the runner restarted (2026-12-02, a test chat in /nonexistent).
        if not os.path.isdir(cwd):
            raise ValueError("文件夹不存在：%s" % cwd)
        if engine and (engine == "claude" or engine.startswith("claude-")):
            return self.new_claude_session(text, cwd, model, attachments, agent, by, engine=engine,
                                           swarm=swarm, worker=worker, title=title, pinned=pinned)
        hit = agyaccount.find(engine)
        if hit is None:
            raise AcpError("Antigravity 账号 %s 未在当前机器配置" % engine)
        aid = hit["id"]
        last = None
        for attempt in range(5):
            try:
                result = ACP.call("session/new", {"cwd": cwd, "mcpServers": []}, timeout=120, account=aid) or {}
                break
            except AcpError as e:
                last = e
                time.sleep(3)
        else:
            raise last
        sid = result["sessionId"]
        # Before the Session exists: `loaded` and every pool lookup ask which account serves it.
        self.set_agy_account(sid, aid)
        self.record_agy_host(sid, ACP.get(cwd, account=aid))
        self.mark_board(sid, agent)
        t = now()
        with self.lock:
            s = self.sessions[sid] = Session(sid, "cli")
            s.cwd = cwd
            s.loaded = True
            s.updated = t
            self._register_spawned_worker_locked(sid, agent=agent, swarm=swarm, worker=worker, title=title, pinned=pinned, ts=t)
            self._mark_user_activity_locked(s, ts=t)
        self._models(s, result)
        # agy starts every conversation on its own last-used model; the runner's Default Model wins.
        model = model or self.default_model
        if model and model != s.model:
            try:
                self.set_model(s, model)
            except AcpError as e:
                log("set_model failed", e)
        if not agent:
            self.on_board(s, aid)
        if text or attachments:
            self.send(s, text, attachments, by=by)
        return s

    def send(self, s, text, attachments=None, invert=False, shown=None, by=None):
        """`by` names who sent it when that is not the user: "board" or "runner" (see remember_author)."""
        if s.source not in ("cli", "claude"):
            raise ReadOnly()
        remember_author(s.id, text, by)
        q = s.question
        if q and text and not attachments:
            # A message while the agent waits on a question answers it in words when the form
            # accepts free text (or the text matches a fixed choice). A pure-enum form like
            # Claude Code's refusal-fallback prompt must not swallow unrelated chat text: decline
            # it and let the message proceed into the next turn.
            answers = _question_text_answer(q, text)
            if answers is not None:
                if self.drop_question(s, {"answers": answers}):
                    TELEMETRY.record("send", session=s.id, answered=True, chars=len(text))
                    with self.lock:
                        coord_id = self.swarm_of.get(s.id) or s.meta.get("parent")
                        target = self.sessions.get(coord_id) if (coord_id and coord_id != s.id) else s
                        self._mark_user_activity_locked(target)
                    return None
            else:
                self.drop_question(s, {"decline": True})
        elif q:
            self.drop_question(s, {"decline": True})
        if attachments is not None and not isinstance(attachments, list):
            raise ValueError("attachments must be a list")
        decoded = []
        for i, a in enumerate(attachments or []):
            if not isinstance(a, dict):
                raise ValueError("invalid attachment")
            name = clean_filename(a.get("name") or "file", "file")
            raw_b64 = a.get("data")
            if raw_b64 is None:
                raw_b64 = ""
            if not isinstance(raw_b64, str):
                raise ValueError("attachment data must be a base64 string")
            b64_clean = "".join(raw_b64.split())
            try:
                data = base64.b64decode(b64_clean, validate=True)
            except (binascii.Error, ValueError):
                raise ValueError("invalid base64 attachment data")
            mime = (a.get("mime") or "").strip() or sniff_mime(data)
            decoded.append((i, name, b64_clean, data, mime))
        blocks, names, saved_images, written_paths = [], [], [], []
        try:
            for i, name, b64_clean, data, mime in decoded:
                folder = os.path.join(UPLOADS, s.id)
                os.makedirs(folder, exist_ok=True)
                stored = "%d-%d-%s-%s" % (int(now()), i, uuid.uuid4().hex[:6], name)
                path = os.path.join(folder, stored)
                with open(path, "wb") as f:
                    f.write(data)
                written_paths.append(path)
                names.append(name)
                is_image = mime.lower().startswith("image/")
                if is_image:
                    url = "/v1/sessions/%s/uploads/%s" % (quote(s.id, safe=""), quote(stored, safe=""))
                    saved_images.append({"name": name, "mime": mime, "url": url, "thumbUrl": url, **image_meta(data)})
                if is_image and (s.source == "claude" or ACP.caps.get("image")):
                    blocks.append({"type": "image", "mimeType": mime, "data": b64_clean})
                else:
                    blocks.append({"type": "text", "text": "附件 %s 已保存在 %s" % (name, path)})
        except Exception:
            for p in written_paths:
                try:
                    os.unlink(p)
                except OSError:
                    pass
            raise
        # the user's own messages carry the time he sent them; board posts carry theirs already, and a slash
        # command must stay the whole text so the engine still reads it as one.
        stamped = text
        if by is None and not text.lstrip().startswith("/"):
            stamp = sent_at_block(now())
            stamped = "%s\n\n%s" % (text, stamp) if text else stamp
        prompt = ([{"type": "text", "text": stamped}] if stamped else []) + blocks
        # invert (⌘⏎ in the app): queue when the setting steers, steer when it queues.
        steer = steering() != bool(invert)
        # agy steers by itself when a prompt arrives during a turn and its own setting says
        # send-immediately: the turn goes on with the new message and nothing is stopped. Only a
        # one-off steer against agy's queue setting still has to cancel, which stops subagents too.
        native = steer and s.source != "claude" and agy_steers()
        # A turn parked in swarm_wait takes a message (steered or queued behind it) only once the wait
        # returns, which may be hours: stop the wait and start a turn with the message instead.
        parked = bool(s.turn and s.waiting and s.last_step and s.last_step[2] == "swarm_wait")
        if parked:
            native = False
        with self.lock:
            was_busy = s.busy
            was_answered = s.answered
            was_waiting_schedule = bool(s.turn and s.waiting and not parked and now() - s.updated >= ANSWERED_AFTER)
            ours, loaded = s.turn, s.loaded
            # An agy turn with a schedule or background task keeps session/prompt open after the agent
            # has finished answering (s.answered) or parked on a quiet schedule. Treat it as idle and
            # send straight away instead of queueing behind a prompt that will not return on its own.
            idle_open = (s.source != "claude" and ours and not parked and not s.queue
                         and (was_answered or was_waiting_schedule))
            # Claude Code keeps session/prompt open after its reply while background subagents, background
            # commands or a Stop hook run, and a cancel there kills every background task (2026-12-03: three
            # subagents killed twice, once by the user's next message and once by a board post). Once its last step
            # is a finished reply it takes a new prompt as it is (claude-agent-acp queues prompts and runs this
            # one at once), so only a reply still streaming or a tool call in flight is steered with a cancel.
            claude_answered = (s.source == "claude" and ours and not parked and not s.queue and not s.streaming
                               and bool(s.last_step) and s.last_step[0] == 15 and s.last_step[1] in DONE)
            idle_open = idle_open or claude_answered
            active_turn = ours and not idle_open
            busy = was_busy if s.source != "claude" else ((s.working or s.turn) and not claude_answered)
            should_queue = active_turn and not native and not parked
            show_queued = should_queue and not steer
            self.live_seq += 1
            live_id = "live%d" % self.live_seq
            # Below the streaming tail (2000000000+): the message stays the newest bubble until agy
            # takes it in, which is also where its saved copy lands.
            item = {"id": live_id, "ord": 2050000000 + self.live_seq, "kind": "user",
                    "text": strip_hidden_blocks(text) if shown is None else shown,
                    "ts": now(), "live": True, "base": s.user_steps, "steer": steer,
                    **({"by": by} if by else {})}
            # agy takes a message sent into its running turn only at its next step, which can be
            # minutes away while the model writes a long tool call: the app shows it waiting behind
            # that step instead of as stuck on its way (app-bugs#198).
            if native and active_turn and busy:
                item["behind"] = True
            if names:
                item["attachments"] = names
            if saved_images:
                item["media"] = [dict(m, id="%s-%d" % (live_id, idx)) for idx, m in enumerate(saved_images)]
            s.sent[item["id"]] = prompt
            if not show_queued:
                s.last_send = item["ts"]
                s.pending = [p for p in s.pending if p.get("kind") != "error"]
            s.pending.append(item)
            t = now()
            if not show_queued:
                s.updated = t
            if s.role != "worker":
                self._mark_user_activity_locked(s, ts=t)
            else:
                self._pending_notify.pop(s.id, None)
            s.dirty = True
            public = {k: v for k, v in item.items() if k not in ("base", "steer")}
            if should_queue:
                # Only mark as `queued` (shown in the Queued tray) when the user actually asked to
                # queue (!steer). A steered send on Claude Code (or one-off steer against a queue
                # setting) cancels the running turn right away and holds in s.queue only for the
                # cancel round-trip: keep it as a blue bubble throughout.
                if show_queued:
                    item["queued"] = True
                    public["queued"] = True
                s.queue.append(item)
            else:
                s.turn = True
        self.wake()
        TELEMETRY.record("send", session=s.id, busy=busy, steer=steer, native=native, parked=parked,
                         queued=bool(show_queued),
                         chars=len(text if shown is None else shown), attachments=len(attachments or []))
        cancel_later = False
        if (steer and busy and not native) or parked:
            # Steer: stop what the agent is doing so it reads this now. Only notify inline when
            # agy is already ready and loaded so HTTP 202 never blocks on ACP startup/load.
            TELEMETRY.record("cancel", session=s.id, reason="steer")
            if loaded and (CLAUDE.ready_for(getattr(s, "account", None)) if s.source == "claude" else ACP.ready.is_set()):
                try:
                    self.rpc(s).notify("session/cancel", {"sessionId": s.id})
                except AcpError as e:
                    log("cancel failed", s.id, e)
            elif not active_turn or parked:
                cancel_later = True
        if not should_queue:
            threading.Thread(
                target=self._prompt,
                args=(s, [item], 1.0 if (steer and busy and not native) or parked else 0, cancel_later),
                daemon=True,
            ).start()
        return public

    def _prompt(self, s, items, delay=0, cancel_first=False):
        if delay and not cancel_first:
            time.sleep(delay)
        try:
            while items:
                if not s.loaded:
                    # The app shows this wait as its own line: starting agy for the folder (no process
                    # ready yet) or loading the conversation into the running one.
                    kind = "load" if self.acp_of(s).ready.is_set() else "agy"
                    t_start = now()
                    with self.lock:
                        for it in items:
                            it["starting"] = kind
                        s.dirty = True
                    self.wake()
                    try:
                        self.ensure_loaded(s)
                        with self.lock:
                            secs = round(now() - t_start, 3)
                            s.last_start = {"at": t_start, "secs": secs, "kind": kind}
                            for it in items:
                                it.pop("starting", None)
                                it["startSecs"], it["startKind"] = secs, kind
                            s.dirty = True
                        TELEMETRY.record("load", session=s.id, start=kind, ms=round((now() - t_start) * 1000))
                    except Exception as e:
                        error = str(e) or "对话载入失败"
                        with self.lock:
                            all_items = list(items) + list(s.queue)
                            s.queue.clear()
                            for it in all_items:
                                it.pop("queued", None)
                                s.sent.pop(it["id"], None)
                            self.live_seq += 1
                            s.pending.append({"id": "live%d" % self.live_seq, "ord": 2100000000 + self.live_seq,
                                              "kind": "error", "text": error, "ts": now(), "live": True,
                                              "base": s.user_steps, "planner_base": s.planner_done})  # nothing was sent: gone with the next message
                            if not s.inflight:
                                if s.turn:
                                    s._turn_dropped_at = time.monotonic()
                                s.turn = False
                            s.dirty = True
                            s.flush()
                        items = []
                        return
                if cancel_first:
                    cancel_first = False
                    TELEMETRY.record("cancel", session=s.id, reason="steer")
                    try:
                        self.rpc(s).notify("session/cancel", {"sessionId": s.id})
                    except Exception as e:
                        log("cancel failed", s.id, e)
                    if delay:
                        time.sleep(delay)
                with self.lock:
                    # Stop pressed while agy was still starting or loading the conversation: the cancel
                    # reached agy before the prompt did, so the message must not go out after it.
                    stopped = [it for it in items if it.get("ts", 0) <= s.stopped_at]
                    for it in stopped:
                        s.sent.pop(it["id"], None)
                        s.pending = [p for p in s.pending if p is not it]
                    items = [it for it in items if it not in stopped]
                    prompt = []
                    if items:
                        s.pending = [p for p in s.pending if p.get("kind") != "error"]
                    # This prompt's message lands in the file as user step base + 1: an error of it shows
                    # until the conversation moves past that, not past the next one.
                    base = s.user_steps
                    for item in items:
                        item.pop("queued", None)
                        item["base"] = s.user_steps
                        item["ts"] = now()
                        s.last_send = item["ts"]
                        prompt += s.sent.pop(item["id"], [])
                    s.tail_open = False
                    s.dirty = True
                items = []
                error = None
                if prompt:
                    t0 = now()
                    with self.lock:
                        s.inflight += 1
                        if s.stream is None or s.inflight == 1:
                            s.stream = {"start": t0, "first": None, "text": None, "last": None, "gap": 0.0, "updates": 0}
                    stop = None
                    st = {}
                    overlapping = 0
                    try:
                        # No deadline: a coordinator's turn stays open for as long as its swarm runs (hours,
                        # past any limit), and a steer is answered only when the whole turn ends. agy
                        # answers a cancel, and its exit fails every call still waiting.
                        try:
                            result = self.rpc(s).call("session/prompt", {"sessionId": s.id, "prompt": prompt}, timeout=None) or {}
                        except AcpError as e:
                            # The process does not hold the conversation although we took it as loaded: a host
                            # started before it tracked session/close still reported a released conversation as
                            # loaded when the runner restarted (2026-12-03, every prompt of one worker failed
                            # with this). Load it again and send once more.
                            if not str(e).startswith("Resource not found"):
                                raise
                            log("conversation not held by its process, loading it again", s.id)
                            with self.lock:
                                s.loaded = False
                            acp = self.acp_of(s)
                            with acp.lock:
                                acp.adopted.pop(s.id, None)
                            self.ensure_loaded(s)
                            result = self.rpc(s).call("session/prompt", {"sessionId": s.id, "prompt": prompt}, timeout=None) or {}
                        stop = result.get("stopReason")
                        if stop not in (None, "end_turn", "cancelled"):
                            error = stop
                    except AcpError as e:
                        if str(e) == "agy restarted" and s.stopped_at >= t0 - 1.0:
                            stop = "cancelled"
                        else:
                            error = str(e)
                    except Exception as e:
                        log("prompt unexpected error", s.id, traceback.format_exc())
                        error = str(e) or "发送失败"
                    finally:
                        with self.lock:
                            s.inflight = max(0, s.inflight - 1)
                            st = s.stream or {}
                            overlapping = s.inflight
                            if not s.inflight:
                                s.stream = None
                    end = now()
                    first, text = st.get("first"), st.get("text")
                    TELEMETRY.record("prompt", session=s.id, ms=(end - t0) * 1000, stop=stop, error=error,
                                     first_update_ms=round((first - t0) * 1000) if first and first >= t0 else None,
                                     first_text_ms=round((text - t0) * 1000) if text and text >= t0 else None,
                                     max_gap_ms=round(max(st.get("gap", 0), end - (st.get("last") or st.get("start") or end)) * 1000),
                                     updates=st.get("updates"), overlapping=overlapping)
                plan = None
                if error:
                    try:
                        plan = s.load_db()
                    except Exception:
                        plan = None
                with self.lock:
                    if error:
                        if plan is not None:
                            try:
                                s.apply_db(plan)
                            except Exception:
                                pass
                        self.live_seq += 1
                        s.pending.append({"id": "live%d" % self.live_seq, "ord": 2100000000 + self.live_seq, "kind": "error",
                                          "text": error, "ts": now(), "live": True,
                                          "base": max(base + 1, s.user_steps), "planner_base": s.planner_done})
                    elif prompt:
                        s.pending = [p for p in s.pending if p.get("kind") != "error" or (p.get("ts") or 0) > t0]
                    # Steering sends everything typed meanwhile as one message; queueing takes them in turn.
                    if not s.inflight:
                        items = self._pop_queue_locked(s)
                        if not items:
                            if s.turn:
                                s._turn_dropped_at = time.monotonic()
                            s.turn = False
                    s.dirty = True
        finally:
            with self.lock:
                for it in items:
                    it.pop("queued", None)
                    s.sent.pop(it["id"], None)
                if not s.inflight:
                    if s.queue:
                        next_items = self._pop_queue_locked(s)
                        if next_items:
                            t = now()
                            s.updated = t
                            s.last_send = t
                            for it in next_items:
                                it.pop("queued", None)
                                it["base"] = s.user_steps
                                it["ts"] = t
                            threading.Thread(target=self._prompt, args=(s, next_items), daemon=True).start()
                    else:
                        if s.turn:
                            s._turn_dropped_at = time.monotonic()
                        s.turn = False
                    s.dirty = True
            self.wake()

    @staticmethod
    def _pop_queue_locked(s):
        if not s.queue:
            return []
        # Steered messages waiting on cancel merge into one turn; queued messages go one at a time.
        if s.queue[0].get("steer"):
            n = 0
            while n < len(s.queue) and s.queue[n].get("steer"):
                n += 1
            items = s.queue[:n]
            del s.queue[:n]
            return items
        return [s.queue.pop(0)]

    def drain_idle_queues(self):
        """Dispatch queued messages once a turn finishes even when agy keeps session/prompt open
        (because of an armed schedule, background task, or swarm_wait)."""
        to_start = []
        with self.lock:
            for s in list(self.sessions.values()):
                if not s.queue or s.question:
                    continue
                if s.source == "claude":
                    # Claude Code returns from session/prompt at turn end; only recover if nothing is in flight.
                    # After a runner restart the turn runs on without a call of ours: wait until it is done.
                    if s.inflight or (not s.turn and s.busy):
                        continue
                    cancel_first = False
                else:
                    if s.busy:
                        continue
                    # Wait ANSWERED_AFTER after a schedule step so we do not fire while the model is still
                    # writing its reply right after arming the schedule.
                    if s.waiting and s.last_step and s.last_step[2] == "schedule" and now() - s.updated < ANSWERED_AFTER:
                        continue
                    cancel_first = bool(s.turn and s.waiting and s.last_step and s.last_step[2] == "swarm_wait")
                next_items = self._pop_queue_locked(s)
                if not next_items:
                    continue
                t = now()
                s.updated = t
                s.last_send = t
                s.turn = True
                for it in next_items:
                    it.pop("queued", None)
                    it["base"] = s.user_steps
                    it["ts"] = t
                s.dirty = True
                to_start.append((s, next_items, 1.0 if cancel_first else 0, cancel_first))
        for s, next_items, delay, cancel_first in to_start:
            threading.Thread(target=self._prompt, args=(s, next_items, delay, cancel_first), daemon=True).start()

    def record_error(self, s, text):
        """Record a visible system/swarmd error item on a conversation (cleared on its next user turn)."""
        text = str(text or "").strip()
        if not text:
            return
        with self.lock:
            self.live_seq += 1
            s.pending.append({"id": "live%d" % self.live_seq, "ord": 2100000000 + self.live_seq, "kind": "error",
                              "text": text, "ts": now(), "live": True,
                              "base": s.user_steps, "planner_base": s.planner_done})
            s.dirty = True
        self.wake()

    def cancel(self, s):
        if s.source not in ("cli", "claude"):
            raise ReadOnly()
        with self.lock:
            s.stopped_at = now()
            for q in s.queue:
                s.pending = [p for p in s.pending if p is not q]
                s.sent.pop(q["id"], None)
            s.queue = []
            s.dirty = True
            sent = s.inflight > 0
        TELEMETRY.record("cancel", session=s.id, reason="stop")
        self.drop_question(s)
        try:
            self.rpc(s).notify("session/cancel", {"sessionId": s.id})
        except Exception:
            if sent:
                raise
            # Nothing reached agy yet (it is still starting): `_prompt` drops the message instead.
        self.wake()

    def _apply_claude_model(self, s, model):
        name, effort = claude_split_model(model)
        a = CLAUDE.get(getattr(s, "account", None))
        a.call("session/set_config_option", {"sessionId": s.id, "configId": "model", "value": name}, timeout=60)
        if effort and not CLAUDE_NO_EFFORT.search(name):
            a.call("session/set_config_option", {"sessionId": s.id, "configId": "effort", "value": effort}, timeout=60)

    def switch_claude_account(self, s, engine):
        """Move a Claude Code conversation to another configured account in place (same sessionId).
        Both accounts share ~/.claude/projects, so the next turn resumes the exact transcript on the
        new account's claude-agent-acp host. Best-effort closes the session on the old host so no
        stale subprocess lingers if it switches back later."""
        if s.source != "claude" or not engine:
            return False
        aid = claude_account_by_id(engine)["id"]
        with self.lock:
            old_aid = getattr(s, "account", "claude-code")
            if aid == old_aid:
                return False
            if self._in_turn(s):
                raise Busy("对话正在回复中（含后台任务），稍后再切换账号")
            was_loaded = s.loaded_in == old_aid
            s.account = aid
            s.loaded_in = None
            entry = dict(self.claude.get(s.id) or {"cwd": s.effective_cwd or HOME, "created": now()})
            if aid != "claude-code":
                entry["account"] = aid
            else:
                entry.pop("account", None)
            self.claude[s.id] = entry
            _atomic_write_json(CLAUDE_SESSIONS, self.claude)
            s.dirty = True
        old_acp = CLAUDE.by_account.get(old_aid)
        if old_acp and not old_acp.stopped and old_acp.ready.is_set():
            with old_acp.lock:
                was_adopted = old_acp.adopted.pop(s.id, None) is not None
            if was_loaded or was_adopted:
                try:
                    old_acp.call("session/close", {"sessionId": s.id}, timeout=10)
                except (AcpError, OSError) as e:
                    log("claude session/close failed", s.id, old_aid, e)
        return True

    def switch_agy_account(self, s, engine):
        """Move an Antigravity conversation to another configured account in place (same conversation id).
        The accounts share agy's conversation databases, so the next turn loads the same conversation into
        the new account's agy process. The old host is closed and marked stale for this conversation so a
        future switch back restarts the old host instead of letting its stale RAM cache overwrite SQLite."""
        if s.source != "cli" or not engine:
            return False
        hit = agyaccount.find(engine)
        if hit is None:
            raise AcpError("Antigravity 账号 %s 未在当前机器配置" % engine)
        aid = hit["id"]
        old_aid = self.agy_account_of(s.id)
        if aid == old_aid:
            return False
        with self.lock:
            if self._in_turn(s):
                raise Busy("对话正在回复中（含后台任务），稍后再切换账号")
            prev_last_host = (self.agy.get(s.id) or {}).get("last_host")
        old_acp = ACP.by_folder.get(AcpPool.key(self.acp_folder(s.id), old_aid))
        was_loaded = s.loaded
        with self.lock:
            s.loaded_in = None
            s.dirty = True
        self.set_agy_account(s.id, aid)
        if prev_last_host:
            self.mark_agy_host_stale(s.id, prev_last_host)
        if old_acp is not None:
            if getattr(old_acp, "host_pid", None):
                self.mark_agy_host_stale(s.id, old_acp.host_pid)
            with old_acp.lock:
                stale_set = getattr(old_acp, "stale_sessions", None)
                if stale_set is not None:
                    stale_set.add(s.id)
        armed = self.leave_agy_host(s, old_acp, "account")
        if old_acp is not None and not old_acp.stopped and old_acp.ready.is_set():
            with old_acp.lock:
                was_adopted = old_acp.adopted.pop(s.id, None) is not None
            if was_loaded or was_adopted:
                try:
                    old_acp.call("session/close", {"sessionId": s.id}, timeout=10)
                except (AcpError, OSError) as e:
                    log("agy session/close failed", s.id, old_aid, e)
        if armed and not s.archived:
            self._tell_schedules_ended(s, armed, aid)
        log("antigravity conversation switched account", s.id, old_aid, "->", aid)
        return True

    def _tell_schedules_ended(self, s, armed, aid):
        """The crons it set on the old account end with that process: say so once its turn is over, and point to the
        board's own wake-up, which no engine process holds."""
        lines = ["- schedule %s" % args[:800] for args, _left in armed]
        text = (RUNNER_NOTE + "这个对话换到了 %s，原账号 agy 进程里你用 schedule 设的定时任务会随那个进程重启一起停掉"
                "（留在旧进程里会和新进程同时写这个对话）。还需要的定时请用 post(to=[你自己], at=...) 设服务端唤醒，"
                "不要再用 schedule：\n%s" % (aid, "\n".join(lines)))

        def run():
            deadline = time.monotonic() + 1800
            time.sleep(10)  # the turn that asked for the switch is about to start
            while self._in_turn(s) and time.monotonic() < deadline:
                time.sleep(5)
            try:
                self.send(s, text, by="runner")
            except Exception as e:
                log("schedule notice failed", s.id, e)

        threading.Thread(target=run, daemon=True).start()

    # Moving a Claude Code conversation to another machine or folder (moving.py) ------------------------------------

    def export_conversation(self, s):
        """The archive of a resting conversation (Claude Code or Antigravity), for swarmd to carry to the machine it
        moves to, or for R2 to keep (state.py)."""
        if isinstance(s, ClaudeSubagent) or s.source not in ("claude", "cli"):
            raise ValueError("only a Claude Code or Antigravity conversation can be packed")
        # A turn that is winding down still shows as at work for a while: wait for it instead of refusing, or the
        # carry loses the whole conversation and the agent starts a new one on the other machine (2026-12-04,
        # @assistant and @agentix-lead). The error a failed turn leaves in `pending` (a quota limit, say) stays there
        # for the app to show and does not mean the conversation is at work: counting it made every agent whose last
        # turn failed impossible to carry.
        busy = lambda: self._in_turn(s) or s.working or any(  # noqa: E731
            not isinstance(p, dict) or p.get("kind") != "error" for p in (s.pending or []))
        deadline = time.monotonic() + EXPORT_WAIT
        while busy() and time.monotonic() < deadline:
            time.sleep(1)
        if busy():
            raise AcpError("the conversation is at work")
        cwd = s.effective_cwd or s.cwd or HOME
        with self.lock:
            entry = dict(self.claude.get(s.id) or {})
            agent = self.board.get(s.id)
            agy_aid = (self.agy.get(s.id) or {}).get("account") or AGY_DEFAULT
            meta = {"session_id": s.id, "cwd": os.path.realpath(cwd), "created": entry.get("created") or now(),
                    "account": (agy_aid if s.source == "cli" else entry.get("account") or "claude-code"),
                    "model": s.model or entry.get("model") or None,
                    "agent": agent or None,
                    "org": dict(self.org["sessions"].get(s.id) or {}),
                    "notify": dict(self.notify_state["sessions"].get(s.id) or {}),
                    "progress": self.progress.get(s.id)}
        if s.source == "cli":
            if not os.path.isfile(os.path.join(DIRS["cli"], "conversations", s.id + ".db")):
                raise KeyError(s.id)
            return moving.pack_agy(DIRS["cli"], s.id, meta)
        path = s.db_path
        if not os.path.exists(path):
            raise KeyError(s.id)
        return moving.pack(path, path[:-len(".jsonl")], dict(meta, engine="claude-code"))

    def import_conversation(self, sid, blob, cwd=None, engine=None, agent=None, swarm=None, worker=False, restore=False):
        """A conversation moved (or restored from R2) here, listed as one of ours, looking and sitting where it did.
        `restore`: the same conversation coming back to another instance of this machine, archived or not as it was.
        Returns its meta (with the git state it left behind)."""
        if not valid_sid(sid):
            raise ValueError("bad conversation id")
        meta = moving.read_meta(blob)
        cwd = os.path.realpath(os.path.expanduser(cwd or meta.get("cwd") or HOME))
        with self.lock:
            s = self.sessions.get(sid)
            if s is not None and (self._in_turn(s) or s.working or s.pending):
                raise AcpError("the conversation is at work here")
        if meta.get("engine") == "antigravity":
            # The workspace path is inside agy's database: only the same path works across machines;
            # on same-machine restore, allow legacy paths that have since been removed (runner falls back to HOME).
            if not restore and (cwd != meta.get("cwd") or not os.path.isdir(cwd)):
                raise AcpError("an Antigravity conversation can only go to the same folder (%s), which is not here" % meta.get("cwd"))
            if s is not None and (s.loaded or getattr(s, "loading", False)):
                acp = s._host_acp()
                self.leave_agy_host(s, acp, "import")
                if acp is not None and not acp.stopped and acp.ready.is_set():
                    with contextlib.suppress(AcpError, OSError):
                        acp.call("session/close", {"sessionId": sid}, timeout=20)
                    with acp.lock:
                        acp.adopted.pop(sid, None)
            moving.unpack_agy(blob, DIRS["cli"], sid)
            # Invalidate every currently running agy host for this conversation so none can overwrite the
            # unpacked SQLite DB with a stale in-memory trajectory cache.
            for a in ACP.procs():
                if getattr(a, "host_pid", None):
                    self.mark_agy_host_stale(sid, a.host_pid)
                with a.lock:
                    a.adopted.pop(sid, None)
                    stale_set = getattr(a, "stale_sessions", None)
                    if stale_set is not None:
                        stale_set.add(sid)
            # The account it ran on, when this machine has it too; otherwise the default one.
            want_acc = engine or meta.get("account")
            self.set_agy_account(sid, want_acc if agyaccount.find(want_acc) is not None else AGY_DEFAULT)
            with self.lock:
                self.sessions.pop(sid, None)
            self._adopt_imported(sid, meta, agent, swarm, worker, restore)
            return meta
        worktree_restore = bool(restore and _is_worktree_cwd(cwd))
        if restore and not os.path.isdir(cwd) and not worktree_restore:
            # Never recreate removed legacy folders (e.g. ~/Projects/...) on fresh/stand-in R2 restore.
            # Worktree sessions keep their ~/worktrees/<agent>/<repo> path and are lazily recreated on first load.
            cwd = HOME
        if not worktree_restore:
            os.makedirs(cwd, exist_ok=True)
        aid = claude_account_by_id(engine or meta.get("account"))["id"]
        moving.unpack(blob, claude_project_dir(cwd), sid, cwd)
        with self.lock:
            entry = {"cwd": cwd, "created": meta.get("created") or now()}
            if aid != "claude-code":
                entry["account"] = aid
            model = meta.get("model")
            if model and claude_split_model(model)[0] != "default":
                entry["model"] = model
            self.claude[sid] = entry
            _atomic_write_json(CLAUDE_SESSIONS, self.claude)
            old = self.sessions.pop(sid, None)
            fresh = self.sessions[sid] = ClaudeSession(sid, cwd, account=aid, model=entry.get("model"))
            fresh.updated = (old.updated if old else 0) or now()
        self._adopt_imported(sid, meta, agent, swarm, worker, restore)
        return meta

    def _adopt_imported(self, sid, meta, agent, swarm, worker, restore):
        t = now()
        agent = agent or meta.get("agent")
        with self.lock:
            org = dict(meta.get("org") or {})
            if not restore:
                org.pop("archived", None)
            if org or not restore:
                mine = dict(self.org["sessions"].get(sid) or {}, **org)
                if not restore:
                    mine.pop("archived", None)
                self.org["sessions"][sid] = mine
                self.save_org()
            notify = meta.get("notify")
            if isinstance(notify, dict) and notify:
                self.notify_state["sessions"][sid] = notify
                self._save_notify_state()
            if meta.get("progress"):
                self.progress[sid] = meta["progress"]
            self._register_spawned_worker_locked(sid, agent=agent, swarm=swarm, worker=worker, ts=t)
            s = self.sessions.get(sid)
            if s is not None:
                s.dirty = True
        self.mark_board(sid, agent)
        self.wake()

    def set_model(self, s, model, engine=None, lazy=False):
        if engine and (engine == "claude" or engine.startswith("claude-")) != (s.source == "claude"):
            # An engine of the other family belongs to a new conversation, never to this one (app-bugs#155).
            raise ValueError("%s 不能切换到 %s：换引擎要开新对话" % (s.id, engine))
        if s.source == "claude" and engine:
            self.switch_claude_account(s, engine)
        if s.source == "cli" and engine:
            self.switch_agy_account(s, engine)
        if s.source == "claude" and lazy and not s.loaded:
            if model:
                s.pending_model = model
                s.model = model
                self._remember_claude_model(s, model)
            s.dirty = True
            return
        was_loaded = s.loaded
        if s.source == "claude":
            s.pending_model = model if (not was_loaded and model) else None
        self.ensure_loaded(s)
        if not model:
            return
        if s.source == "claude":
            if was_loaded or s.model != model:
                self._apply_claude_model(s, model)
            self._remember_claude_model(s, model)
        else:
            ACP.call("session/set_model", {"sessionId": s.id, "modelId": model}, timeout=60)
        s.model = model
        s.dirty = True
        if _is_refusal_fallback_question(s.question):
            # Switching models manually while Claude Code's refusal-fallback prompt is open settles
            # the stale prompt immediately so the refused turn ends and cannot swallow the next send.
            self.drop_question(s, {"decline": True})

    @staticmethod
    def _in_turn(s):
        return bool(s.turn or s.inflight or s.queue or s.running)

    def flush_pending_archives(self):
        ready = []
        with self.lock:
            for sid in list(self.archive_pending):
                s = self.sessions.get(sid)
                if s is None:
                    self.archive_pending.discard(sid)
                elif not self._in_turn(s):
                    self.archive_pending.discard(sid)
                    ready.append(s)
        for s in ready:
            self.organize(s, {"archived": True})

    def organize(self, s, body):
        dispatches = []
        deferred = False
        with self.lock:
            was_archived = s.archived
            mine = self.org["sessions"].setdefault(s.id, {})
            if body.get("archived") is True and self._in_turn(s):
                # Archiving is passive: wait for the current turn to end before archiving and unpinning.
                self.archive_pending.add(s.id)
                deferred = True
            elif "archived" in body:
                self.archive_pending.discard(s.id)
            for key in ("archived", "pinned", "section", "title", "shape", "face", "color"):
                if key in body:
                    if deferred and (key == "archived" or (key == "pinned" and body[key] is False)):
                        continue
                    value = body[key]
                    if isinstance(value, str):
                        value = value.strip()
                    if key == "pinned" and value and (s.archived or s.id in self.archive_pending):
                        continue  # archived (or pending-archive) conversations cannot be pinned
                    if value in (None, "") or (value is False and not s.meta.get(key)):
                        mine.pop(key, None)
                    elif key == "pinned" and mine.get(key) and not isinstance(mine[key], bool):
                        pass  # pinned again (an agent's update): it keeps its place in pin order
                    else:
                        mine[key] = value
            # Archiving clears pin, and unarchiving never restores an older pin.
            if (s.archived or (was_archived and "pinned" not in body)) and mine.get("pinned", s.meta.get("pinned")):
                if s.meta.get("pinned"):
                    mine["pinned"] = False
                else:
                    mine.pop("pinned", None)
            section = mine.get("section")
            if section and section not in self.org["sections"]:
                self.org["sections"].append(section)
            if not was_archived and s.archived:
                mine["archived_at"] = now()
            elif was_archived and not s.archived:
                mine.pop("archived_at", None)
            self.save_org()
            s.dirty = True
            coord = self.swarm_of.get(s.id) or s.meta.get("parent")
            if coord and coord in self.sessions:
                self.sessions[coord].dirty = True  # its row lists the pinned workers and their names
            should_release_worktree = (
                not was_archived and s.archived and s.source == "cli" and _is_worktree_cwd(s.effective_cwd)
            )
            if not was_archived and s.archived:
                self._pending_notify.pop(s.id, None)
                st = self.notify_state["sessions"].get(s.id)
                if isinstance(st, dict):
                    t = now()
                    prev_read_at = float(st.get("read_at") or 0.0)
                    unread_at = float(st.get("unread_at") or 0.0)
                    alert_at = float(st.get("alert_at") or 0.0)
                    cleared_at = float(st.get("cleared_at") or 0.0)
                    was_unread = unread_at > prev_read_at
                    had_pending_alert = alert_at > cleared_at
                    if was_unread or had_pending_alert:
                        st["read_at"] = max(prev_read_at, unread_at, float(st.get("sort_at") or 0.0), t)
                        st["cleared_at"] = max(cleared_at, alert_at, t)
                        self._save_notify_state()
                        badge = self._unread_count_locked()
                        extra = self._recent_cleared_ids_locked([s.id], t)
                        dispatches.append({
                            "kind": "clear",
                            "session_id": s.id,
                            "badge": badge,
                            "extra_session_ids": extra or None,
                        })
            self._emit_list_locked()
        self._dispatch_apns(dispatches)
        if should_release_worktree:
            k = self.acp_key(s.id)
            threading.Thread(target=ACP.stop_if_idle, args=(k,), daemon=True).start()
        return deferred

    def set_sections(self, names):
        with self.lock:
            names = [n.strip() for n in names if isinstance(n, str) and n.strip()]
            self.org["sections"] = list(dict.fromkeys(names))
            for mine in self.org["sessions"].values():
                if mine.get("section") not in self.org["sections"]:
                    mine.pop("section", None)
            self.save_org()
            self.list_sent = None

    def rename_section(self, old, new):
        with self.lock:
            new = new.strip()
            if not new or old not in self.org["sections"]:
                return
            self.org["sections"] = list(dict.fromkeys(new if n == old else n for n in self.org["sections"]))
            for mine in self.org["sessions"].values():
                if mine.get("section") == old:
                    mine["section"] = new
            self.save_org()
            self.list_sent = None

    def save_org(self):
        self.org["sessions"] = {k: v for k, v in self.org["sessions"].items() if v}
        _atomic_write_json(ORGANIZE, self.org, ensure_ascii=False, indent=1)
        r2state.save_org(self.org_blob())

    def org_blob(self):
        with self.lock:
            return json.dumps(self.org, ensure_ascii=False, sort_keys=True).encode()

    def restore_org(self, org):
        """R2's organization, kept apart from the conversations, replaces what their archives brought back."""
        if not isinstance(org, dict) or not isinstance(org.get("sessions"), dict):
            return
        with self.lock:
            self.org = dict(org, sections=list(org.get("sections") or []))
            _atomic_write_json(ORGANIZE, self.org, ensure_ascii=False, indent=1)
            for s in self.sessions.values():
                s.dirty = True
            self.list_sent = None
            self._emit_list_locked()

    def archive_known(self, sids):
        """swarmd's archived conversations of this machine, on every connect: one a disk brought back unarchived (a
        conversation retired by a move, an archived agent's) is archived again, all in one write."""
        changed = 0
        with self.lock:
            for sid in sids or []:
                s = self.sessions.get(sid)
                if s is None or s.archived or self._in_turn(s):
                    continue
                mine = self.org["sessions"].setdefault(sid, {})
                mine["archived"] = True
                if s.meta.get("pinned"):
                    mine["pinned"] = False
                else:
                    mine.pop("pinned", None)
                self.archive_pending.discard(sid)
                s.dirty = True
                changed += 1
            if changed:
                self.save_org()
                self._emit_list_locked()
        if changed:
            log("archived again what swarmd has archived:", changed)
        return changed

    # swarms --------------------------------------------------------------------------------

    def pinned_workers(self, coord):
        """Workers he pinned under this coordinator in the chat list, in pin order (`pinned` holds the
        time it was pinned). Kept here, not per device, so the iPhone, iPad and Mac show the same."""
        sw = self.swarms.get(coord) or {}
        out = []
        seen = set()
        for name, m in (sw.get("members") or {}).items():
            conv = m.get("conversation_id")
            if not conv or m.get("archived"):
                continue
            seen.add(conv)
            s = self.sessions.get(conv)
            if s and s.archived:
                continue
            # The pin is kept by the worker's machine; a worker on another machine has none here, and swarmd's
            # members carry it instead (`pinned`, the time it was pinned).
            mine = self.org["sessions"].get(conv) or {}
            pin = mine["pinned"] if "pinned" in mine else m.get("pinned")
            if not pin:
                continue
            at = 0.0 if isinstance(pin, bool) else float(pin)
            st = self.notify_state["sessions"].get(conv) or {}
            out.append((at, {"id": conv, "name": (s.title if s else None) or m.get("title") or name or "worker",
                             "unread_at": float(st.get("unread_at") or 0.0), "read_at": float(st.get("read_at") or 0.0),
                             "asking": bool(s and s.question)}))
        for conv, w in list(self.spawned_workers.items()):
            if w.get("swarm") != coord or conv in seen:
                continue
            s = self.sessions.get(conv)
            if s and s.archived:
                continue
            pin = (self.org["sessions"].get(conv) or {}).get("pinned")
            if not pin:
                continue
            at = 0.0 if isinstance(pin, bool) else float(pin)
            st = self.notify_state["sessions"].get(conv) or {}
            out.append((at, {"id": conv, "name": (s.title if s else None) or w.get("title") or w.get("name") or "worker",
                             "unread_at": float(st.get("unread_at") or 0.0), "read_at": float(st.get("read_at") or 0.0),
                             "asking": bool(s and s.question)}))
        out.sort(key=lambda x: x[0])
        return [row for _, row in out]

    def members_of(self, coord):
        return (bool((self.swarms.get(coord) or {}).get("members"))
                or bool(self.children.get(coord))
                or any(w.get("swarm") == coord for w in self.spawned_workers.values()))

    def member_model(self, sid):
        coord = self.swarm_of.get(sid)
        if coord:
            sw = self.swarms.get(coord) or {}
            for m in (sw.get("members") or {}).values():
                if m.get("conversation_id") == sid:
                    return _member_raw_model(m)
        sw = self.swarms.get(sid)
        if sw:
            return sw.get("coordinator_model") or None
        return None

    def swarm_counts(self, coord):
        """Lightweight (members, busy) counts for Session.summary() without building full swarm_detail()."""
        sw = self.swarms.get(coord) or {}
        rows = [(m.get("conversation_id"), m) for m in (sw.get("members") or {}).values()]
        total = busy = 0
        for conv, m in rows:
            if m.get("archived"):
                continue
            total += 1
            s = self.sessions.get(conv)
            if s and (s.question or s.busy):
                busy += 1
        return total, busy

    def swarm_detail(self, coord, board_limit=None):
        def _seen_at(s):
            # A worker whose transcript was not read since the runner started has updated 0: the Overview
            # then showed no time and its Agents list fell back to spawn order. Its file's mtime is when it
            # last wrote (as the chat list does for archived rows).
            if not s:
                return 0
            if s.updated:
                return s.updated
            try:
                return os.stat(s.db_path).st_mtime
            except (OSError, TypeError):
                return 0

        sw = self.swarms.get(coord) or {}
        rows = [(name, m.get("conversation_id"), m) for name, m in (sw.get("members") or {}).items()]
        known = {conv for _, conv, _ in rows}
        taken = {name for name, _, _ in rows}
        full_board = sw.get("board") or []
        board_ver = sw.get("board_ver")
        cached_last = sw.get("last_posts") if sw.get("board_snaps_ver") == (board_ver, id(full_board), len(full_board)) else None
        members, sub_members = [], []
        # Subagents: what an agent started inside one tool call (agy's invoke_subagent, Claude Code's
        # Agent). They belong to that agent, not to the board: listed with `kind` "subagent" and their
        # parent's name only while the call runs, never given a color of their own (the app draws them
        # as their parent's hollow clone, 2026-11-30).
        subs = []
        for parent_name, parent in [("coordinator", coord)] + [(n, c) for n, c, _ in rows if c]:
            for child in self.children.get(parent, []):
                cs = self.sessions.get(child)
                if child in known or not cs or not (cs.busy or cs.question):
                    continue
                subs.append((parent_name, parent, cs.title or "subagent", child, cs, None))
            ps = self.sessions.get(parent)
            if isinstance(ps, ClaudeSession):
                for live in ps.live_subagents():
                    subs.append((parent_name, parent, live["name"], live.get("conversation"), None, live))
        for parent_name, parent, base, child, cs, live in subs:
            name, n = base, 1
            while name in taken:  # two subagents with one role must not merge into one member
                n += 1
                name = "%s %d" % (base, n)
            taken.add(name)
            if cs:
                tool = next((i for i in reversed(cs.db_items) if i["kind"] == "tool"), None)
                t = tool["tool"] if tool else {}
                doing = t.get("doing") or ("%s %s" % (t.get("verb") or t.get("name") or "", t.get("summary") or "")).strip()
                since = next((i.get("ts") for i in cs.db_items if i.get("ts")), None)
                steps = sum(1 for i in cs.db_items if i["kind"] == "tool")
            else:
                doing, since, steps = live["doing"], live["since"], live["steps"]
            sub_members.append({"name": name, "kind": "subagent", "parent": parent_name, "parent_conversation": parent,
                                "conversation": child,
                            "state": "asking" if cs and cs.question else "working",
                            "pose": cs.pose if cs else "working", "activity": doing or None,
                            "recent": member_recent(cs) if cs else [], "steps": steps, "since": since,
                            "model": cs.model if cs else None, "updated": cs.updated if cs else (since or 0)})
        for name, conv, m in rows:
            s = self.sessions.get(conv)
            if m.get("archived"):
                state = "killed"
            else:
                state = "working" if s and s.busy else "waiting"
            if s and s.question:
                state = "asking"
            if cached_last is not None:
                last_post = cached_last.get(name)
            else:
                raw_last_post = next((p for p in reversed(full_board) if isinstance(p, dict) and p.get("agent") == name), None)
                if isinstance(raw_last_post, dict):
                    last_post = dict(raw_last_post, text=clip(str(raw_last_post.get("text") or ""), MEMBER_POST_PREVIEW_MAX))
                else:
                    last_post = None
            activity = None
            if s and state == "working":
                tool = next((i for i in reversed(s.db_items) if i["kind"] == "tool"), None)
                if tool:
                    t = tool["tool"]
                    activity = t.get("doing") or ("%s %s" % (t.get("verb") or t["name"], t.get("summary") or "")).strip()
            recent = member_recent(s) if s and state not in ("killed", "stopped") else []
            mine = self.org["sessions"].get(conv) or {}
            member_model = resolve_model_id(
                (s.model if s and s.model else None) or _member_raw_model(m),
                s.models if s else None,
            )
            members.append({"name": name, "kind": "worker", "role": m.get("role"), "conversation": conv, "state": state,
                            "pose": s.pose if s and state not in ("killed", "stopped") else None,
                            "title": mine.get("title"),
                            "display_name": m.get("display_name"), "brief_title": m.get("brief_title"),
                            # A worker started by another worker: who it sits under (none means the coordinator).
                            "parent": m.get("under"),
                            "shape": mine.get("shape"), "face": mine.get("face"), "color": mine.get("color"),
                            "model": member_model, "last_post": last_post, "activity": activity, "recent": recent,
                            "updated": _seen_at(s)})
        members += sub_members
        if board_limit is not None:
            board_has_older = len(full_board) > board_limit
            board_slice = full_board[-board_limit:] if board_limit > 0 else []
        else:
            board_has_older = False
            board_slice = full_board
        out = {
            "id": coord,
            "title": sw.get("title"),
            "members": members,
            "board": board_slice,
            "board_has_older": board_has_older,
            "progress": self.progress.get(coord),
            "channels": sw.get("channels") or [{"name": "main", "topic": "", "archived": False, "createdBy": ""}],
            "frames": sw.get("frames") or [],
            "attention": self._derive_attention(coord, sw, members, full_board),
        }
        if board_slice and isinstance(board_slice[0], dict) and board_slice[0].get("seq") is not None:
            out["board_oldest_seq"] = board_slice[0]["seq"]
        return out

    def emit_swarms(self, quiet=False):
        """Emit incremental swarm updates over SSE."""
        # Standalone chats (not workers of a swarm) while their subagents work, and once more after
        # they all left (the app drops them). A worker's subagents are already emitted under its swarm.
        claude = [sid for sid, s in self.sessions.items() if sid not in self.swarm_of
                  and isinstance(s, ClaudeSession) and s.has_subagents
                  and (s._running_agents() or s._watched_background() or self.swarm_member_snaps.get(sid))]
        child_roots = [sid for sid in self.children if sid not in self.swarm_of]
        for coord in dict.fromkeys(list(self.swarms) + child_roots + claude):
            sw = self.swarms.get(coord)
            d = self.swarm_detail(coord)
            board = d["board"]
            members_payload = {"id": coord, "title": d["title"], "members": d["members"]}
            members_key = json.dumps(members_payload, ensure_ascii=False, sort_keys=True)
            meta_payload = {
                "channels": d["channels"],
                "frames": d["frames"],
                "attention": d["attention"],
            }
            meta_key = json.dumps(meta_payload, ensure_ascii=False, sort_keys=True)
            if sw is not None:
                ver = (sw.get("board_ver"), id(board), len(board))
                if sw.get("board_snaps_ver") == ver and sw.get("board_snaps") is not None:
                    board_snaps = sw["board_snaps"]
                else:
                    board_snaps = [json.dumps(p, ensure_ascii=False, sort_keys=True) for p in board]
                    sw["board_snaps"] = board_snaps
                    sw["board_snaps_ver"] = ver
            else:
                board_snaps = [json.dumps(p, ensure_ascii=False, sort_keys=True) for p in board]

            prev_members = self.swarm_members_sent.get(coord)
            prev_board = self.swarm_board_sent.get(coord)
            prev_meta = self.swarm_meta_sent.get(coord)
            members_changed = members_key != prev_members
            meta_changed = prev_meta is not None and meta_key != prev_meta

            if prev_board is None:
                board_mode = "init" if board else None
                board_delta = board
            elif board_snaps is prev_board:
                board_mode, board_delta = None, []
            else:
                board_mode, start = board_change(prev_board, board_snaps)
                board_delta = board[start:]

            if not members_changed and board_mode is None and not meta_changed:
                if prev_meta is None:
                    self.swarm_meta_sent[coord] = meta_key
                continue

            self.swarm_members_sent[coord] = members_key
            prev_snaps = self.swarm_member_snaps.get(coord) or {}
            snaps = {m.get("name"): json.dumps(m, ensure_ascii=False, sort_keys=True) for m in d["members"]}
            self.swarm_member_snaps[coord] = snaps
            self.swarm_board_sent[coord] = board_snaps
            self.swarm_meta_sent[coord] = meta_key
            # A chat without a board whose subagents came or went: its own state carries how many work now
            # (`subagents`), and nothing else sends it while its transcript stays still.
            ps = self.sessions.get(coord)
            if members_changed and ps and sw is None:
                ps.send_state(quiet)

            if quiet:
                continue

            if board_mode == "reset":
                EVENTS.emit("swarm", swarm=d)
            else:
                if members_changed:
                    # Only changed members plus the ordered list of names.
                    EVENTS.emit("swarm_members_delta", id=coord, title=d["title"],
                                members=[m for m in d["members"] if prev_snaps.get(m.get("name")) != snaps[m.get("name")]],
                                names=[m.get("name") for m in d["members"]])
                if board_mode in ("init", "append") and board_delta:
                    EVENTS.emit("swarm_board", id=coord, append=board_delta)
                if meta_changed:
                    EVENTS.emit(
                        "swarm_meta",
                        id=coord,
                        channels=d["channels"],
                        frames=d["frames"],
                        attention=d["attention"],
                    )

    # artifacts & controlled brain files ----------------------------------------------------

    def _load_artifact_approvals(self):
        try:
            with open(artifacts_state_path(), encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("approvals"), dict):
                self.artifact_approvals = data["approvals"]
        except (OSError, ValueError):
            self.artifact_approvals = {}

    def _save_artifact_approvals(self):
        clean = {sid: m for sid, m in self.artifact_approvals.items() if isinstance(m, dict) and m}
        self.artifact_approvals = clean
        _atomic_write_json(artifacts_state_path(), {"approvals": clean}, ensure_ascii=False, indent=1)

    def _brain_dir_for(self, sid):
        if not valid_sid(sid):
            raise KeyError(sid)
        with self.lock:
            s = self.sessions.get(sid)
            if s is not None:
                return s.source, os.path.join(DIRS[s.source], "brain", sid)
        try:
            s = self.get(sid)
            return s.source, os.path.join(DIRS[s.source], "brain", sid)
        except KeyError:
            pass
        for source, root in DIRS.items():
            bdir = os.path.join(root, "brain", sid)
            if os.path.isdir(bdir):
                return source, bdir
        raise KeyError(sid)

    def _allowed_swarm_frame_paths(self, sid):
        """Realpaths of allowlisted progress reel frames belonging to sid's swarm."""
        out = set()
        with self.lock:
            coord = sid if sid in self.swarms else self.swarm_of.get(sid)
            if coord and coord in self.swarms:
                fp = self.swarms[coord].get("frame_paths") or {}
                out.update(fp.values())
        return out

    def _validate_rel_parts(self, rel_parts):
        if not rel_parts:
            raise ForbiddenError("empty path")
        cleaned = []
        for raw_seg in rel_parts:
            seg = unquote(raw_seg)
            if not seg or seg in (".", "..") or "/" in seg or "\\" in seg or "\x00" in seg:
                raise ForbiddenError("invalid path segment")
            cleaned.append(seg)
        return cleaned

    def artifact_key_for(self, sid):
        if not valid_sid(sid):
            raise KeyError(sid)
        with self.lock:
            name = next((n for n, v in self.board_names.items() if v == sid), None)
        return name if name and valid_sid(name) else sid

    def artifacts_dir_for(self, sid):
        """sid's own artifacts folder: ~/artifacts/<board id>, else ~/artifacts/<conversation id>."""
        return os.path.join(ARTIFACTS, self.artifact_key_for(sid))

    def _artifact_file(self, sid, segs):
        """A file of sid's artifacts folder: no hidden segment anywhere, allowed extension."""
        if any(seg.startswith(".") for seg in segs):
            return None
        root = self.artifacts_dir_for(sid)
        safe = within_dir(root, os.path.join(root, *segs))
        if safe and os.path.isfile(safe) and os.path.splitext(safe)[1].lower() in BRAIN_ALLOWED_EXT:
            return safe
        return None

    def resolve_brain_file(self, sid, rel_parts):
        """Resolve a controlled file of sid's artifacts folder, else under brain/<sid>/, with strict
        realpath & extension checks."""
        segs = self._validate_rel_parts(rel_parts)
        rel_str = "/".join(segs)
        own = self._artifact_file(sid, segs)
        if own:
            st = os.stat(own)
            if st.st_size > BRAIN_MAX_BYTES:
                raise BodyTooLarge("file exceeds 16 MB limit")
            with self.lock:
                s = self.sessions.get(sid)
            return (s.source if s is not None else None), own, st, BRAIN_ALLOWED_EXT[os.path.splitext(own)[1].lower()], rel_str
        source, brain_dir = self._brain_dir_for(sid)
        target = os.path.join(brain_dir, *segs)
        safe = within_dir(brain_dir, target)
        if not safe:
            raise ForbiddenError("path escapes brain directory")
        if segs[0] == ".system_generated":
            allowed_frames = self._allowed_swarm_frame_paths(sid)
            swarm_prefix = os.path.realpath(os.path.join(brain_dir, ".system_generated", "swarm"))
            in_swarm = within_dir(swarm_prefix, safe) is not None
            if not (in_swarm and safe in allowed_frames):
                raise ForbiddenError("access to .system_generated is forbidden")
        elif segs[0].startswith("."):
            raise ForbiddenError("hidden path is forbidden")
        ext = os.path.splitext(safe)[1].lower()
        content_type = BRAIN_ALLOWED_EXT.get(ext)
        if not content_type:
            raise ForbiddenError("unsupported file extension")
        if not os.path.isfile(safe):
            raise KeyError(rel_str)
        try:
            st = os.stat(safe)
        except OSError:
            raise KeyError(rel_str)
        if st.st_size > BRAIN_MAX_BYTES:
            raise BodyTooLarge("file exceeds 16 MB limit")
        return source, safe, st, content_type, rel_str

    def _tool_artifacts_for(self, sid, source):
        """Collect latest ArtifactMetadata per relPath from DB items."""
        out = {}
        with self.lock:
            s = self.sessions.get(sid)
            db_items = list(s.db_items) if s is not None else []
        for it in db_items:
            if it.get("kind") != "tool":
                continue
            art = (it.get("tool") or {}).get("artifact")
            if isinstance(art, dict) and art.get("relPath"):
                out[art["relPath"]] = art
        return out

    def _own_artifacts(self, sid):
        """rel -> realpath of the files in sid's artifacts folder, subfolders included."""
        root = self.artifacts_dir_for(sid)
        out = {}
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            for name in sorted(filenames):
                if (name.startswith(".") or name.endswith(".metadata.json")
                        or os.path.splitext(name)[1].lower() not in BRAIN_ALLOWED_EXT):
                    continue
                safe = within_dir(root, os.path.join(dirpath, name))
                if safe and os.path.isfile(safe):
                    out[os.path.relpath(os.path.join(dirpath, name), root).replace(os.sep, "/")] = safe
                if len(out) >= ARTIFACTS_MAX_FILES:
                    return out
        return out

    def scan_session_artifacts(self, sid, source=None):
        """Scan sid's artifacts folder and brain/<sid>/ for user artifacts, companion *.metadata.json,
        tool metadata & approvals. A name in both is the artifacts folder's."""
        if not valid_sid(sid):
            return []
        own = self._own_artifacts(sid)
        brain_dir = None
        if source is None:
            try:
                source, brain_dir = self._brain_dir_for(sid)
            except KeyError:
                pass
        elif source in DIRS:
            brain_dir = os.path.join(DIRS[source], "brain", sid)
        if not own and not (brain_dir and os.path.isdir(brain_dir)):
            with self.lock:
                if self.artifacts_by_session.get(sid):
                    self.artifacts_by_session[sid] = []
            return []
        tool_meta = self._tool_artifacts_for(sid, source) if brain_dir else {}
        candidates = {}  # rel -> full_path
        if brain_dir and os.path.isdir(brain_dir):
            try:
                for entry in os.scandir(brain_dir):
                    name = entry.name
                    if name.startswith(".") or name == "scratch" or name.endswith(".metadata.json"):
                        continue
                    try:
                        if not entry.is_file(follow_symlinks=True):
                            continue
                    except OSError:
                        continue
                    ext = os.path.splitext(name)[1].lower()
                    if ext not in BRAIN_ALLOWED_EXT:
                        continue
                    safe = within_dir(brain_dir, entry.path)
                    if safe:
                        candidates[name] = safe
            except OSError:
                pass
        candidates.update(own)
        for rel in tool_meta:
            if rel in candidates:
                continue
            segs = [seg for seg in rel.split("/") if seg]
            if not segs or segs[0].startswith(".") or segs[0] == "scratch":
                continue
            ext = os.path.splitext(rel)[1].lower()
            if ext not in BRAIN_ALLOWED_EXT:
                continue
            safe = within_dir(brain_dir, os.path.join(brain_dir, *segs))
            if safe and os.path.isfile(safe):
                candidates[rel] = safe

        approvals_changed = False
        out = []
        with self.lock:
            sess_approvals = dict(self.artifact_approvals.get(sid) or {})
        for rel, safe in candidates.items():
            try:
                st = os.stat(safe)
            except OSError:
                continue
            if st.st_size > BRAIN_MAX_BYTES:
                continue
            file_meta = {}
            meta_path = safe + ".metadata.json"
            if os.path.isfile(meta_path):
                try:
                    with open(meta_path, "r", encoding="utf-8") as mf:
                        raw_meta = json.load(mf)
                    parsed = _parse_artifact_metadata(raw_meta)
                    if parsed:
                        file_meta = parsed
                except (OSError, ValueError):
                    pass
            tmeta = tool_meta.get(rel) or {}
            summary = file_meta.get("summary") or tmeta.get("summary") or ""
            updated_at = file_meta.get("updatedAt") or _iso_utc(st.st_mtime)
            if "userFacing" in file_meta:
                user_facing = bool(file_meta["userFacing"])
            elif "userFacing" in tmeta:
                user_facing = bool(tmeta["userFacing"])
            else:
                user_facing = True
            request_feedback = bool(tmeta.get("requestFeedback") or file_meta.get("requestFeedback"))
            rec = sess_approvals.get(rel)
            approved = False
            approved_at = None
            if isinstance(rec, dict) and rec.get("approvedAt") is not None:
                rec_mtime = float(rec.get("mtime") or 0.0)
                if abs(rec_mtime - st.st_mtime) < 1e-4:
                    approved = True
                    approved_at = rec.get("approvedAt")
                else:
                    # Artifact file was modified since approval: automatically reset approved
                    sess_approvals.pop(rel, None)
                    approvals_changed = True
            out.append({
                "id": rel,
                "name": os.path.basename(rel),
                "relPath": rel,
                "kind": _artifact_kind(rel),
                "summary": summary,
                "updatedAt": updated_at,
                "mtime": st.st_mtime,
                "size": st.st_size,
                "userFacing": user_facing,
                "requestFeedback": request_feedback,
                "approved": approved,
                "approvedAt": approved_at,
                "url": "/v1/sessions/%s/brain/%s" % (quote(sid, safe=""), quote(rel, safe="/")),
            })
        out.sort(key=lambda a: (-(a.get("mtime") or 0.0), a["relPath"]))
        with self.lock:
            self.artifacts_by_session[sid] = out
            if approvals_changed:
                if sess_approvals:
                    self.artifact_approvals[sid] = sess_approvals
                else:
                    self.artifact_approvals.pop(sid, None)
                try:
                    self._save_artifact_approvals()
                except OSError:
                    pass
        return out

    def session_artifacts(self, sid, refresh=True):
        if refresh:
            return self.scan_session_artifacts(sid)
        with self.lock:
            return list(self.artifacts_by_session.get(sid) or [])

    def emit_artifacts(self, quiet=False):
        with self.lock:
            sids = list(self.artifacts_by_session.keys())
        for sid in sids:
            arts = self.artifacts_by_session.get(sid) or []
            snap = json.dumps(arts, ensure_ascii=False, sort_keys=True)
            prev = self.artifacts_sent.get(sid)
            if snap == prev:
                continue
            self.artifacts_sent[sid] = snap
            if quiet or (prev is None and not arts):
                continue
            EVENTS.emit("artifacts", session=sid, artifacts=arts)
            try:
                r2state.sync_artifacts(self.artifact_key_for(sid))
            except Exception:
                pass

    def artifact_detail(self, sid, rel_parts):
        source, safe, st, content_type, rel_str = self.resolve_brain_file(sid, rel_parts)
        arts = self.scan_session_artifacts(sid, source=source)
        summary = next((a for a in arts if a["relPath"] == rel_str), None)
        if summary is None:
            summary = {
                "id": rel_str,
                "name": os.path.basename(rel_str),
                "relPath": rel_str,
                "kind": _artifact_kind(rel_str),
                "summary": "",
                "updatedAt": _iso_utc(st.st_mtime),
                "mtime": st.st_mtime,
                "size": st.st_size,
                "userFacing": True,
                "requestFeedback": False,
                "approved": False,
                "approvedAt": None,
                "url": "/v1/sessions/%s/brain/%s" % (quote(sid, safe=""), quote(rel_str, safe="/")),
            }
        ext = os.path.splitext(safe)[1].lower()
        content = None
        if ext in BRAIN_TEXT_EXT:
            with open(safe, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
        return {"artifact": summary, "content": content, "mime": content_type}

    def artifact_feedback(self, sid, rel_parts, action, text=""):
        action = str(action or "").strip().lower()
        text = str(text or "").strip()
        if action not in ("proceed", "comment"):
            raise ValueError("action must be 'proceed' or 'comment'")
        if action == "comment" and not text:
            raise ValueError("comment text is required")
        source, safe, st, _, rel_str = self.resolve_brain_file(sid, rel_parts)
        s = self.get(sid)
        if s.source != "cli":
            raise ReadOnly()

        mode = "message"
        sent_item = None
        answered_acp = False
        with self.lock:
            q = s.question
            has_slot = bool(q and q.get("id") in self.requests)
        if has_slot and q:
            options = q.get("options") or []
            questions = q.get("questions") or []
            if action == "proceed":
                if options:
                    pick = next(
                        (o for o in options if re.search(r"proceed|approve|allow|accept|yes", str(o.get("name") or o.get("id") or ""), re.I)),
                        options[0],
                    )
                    if pick and pick.get("id"):
                        answered_acp = self.drop_question(s, {"option": pick["id"]})
                elif questions:
                    first = questions[0]
                    val = text or "Proceed"
                    ans = {"answers": {first["other"]: val} if first.get("other") else {first["key"]: val}}
                    answered_acp = self.drop_question(s, ans)
            elif action == "comment" and questions:
                first = questions[0]
                ans = {"answers": {first["other"]: text} if first.get("other") else {first["key"]: text}}
                answered_acp = self.drop_question(s, ans)

        if answered_acp:
            mode = "acp"
        else:
            if action == "proceed":
                msg = "Proceed" if not text else ("Proceed\n\n%s" % text)
            else:
                msg = "Feedback on %s:\n%s" % (rel_str, text)
            sent_item = self.send(s, msg)

        if action == "proceed":
            with self.lock:
                self.artifact_approvals.setdefault(sid, {})[rel_str] = {
                    "approvedAt": now(),
                    "mtime": st.st_mtime,
                }
                self._save_artifact_approvals()

        arts = self.scan_session_artifacts(sid, source=source)
        self.emit_artifacts(quiet=False)
        updated = next((a for a in arts if a["relPath"] == rel_str), None)
        out = {"ok": True, "mode": mode, "artifact": updated}
        if sent_item is not None:
            out["item"] = sent_item
        return out

    # swarm metadata (channels / frames / attention) ----------------

    @staticmethod
    def _channel_registry(board):
        by_name = {"main": {"name": "main", "topic": "", "archived": False, "createdBy": ""}}
        for m in board:
            if not isinstance(m, dict):
                continue
            ctrl = m.get("control")
            if isinstance(ctrl, dict) and isinstance(ctrl.get("channel"), str) and ctrl["channel"].strip():
                ch = ctrl["channel"].strip()
                op = ctrl.get("op")
                if op == "create":
                    if ch not in by_name:
                        by_name[ch] = {
                            "name": ch,
                            "topic": str(ctrl.get("topic") or "")[:160],
                            "archived": False,
                            "createdBy": str(m.get("agent") or ""),
                        }
                elif op == "archive":
                    entry = by_name.setdefault(ch, {"name": ch, "topic": "", "archived": True, "createdBy": ""})
                    entry["archived"] = True
            ch_post = m.get("channel")
            if isinstance(ch_post, str) and ch_post.strip() and ch_post.strip() not in by_name:
                by_name[ch_post.strip()] = {"name": ch_post.strip(), "topic": "", "archived": False, "createdBy": ""}
        return list(by_name.values())

    @staticmethod
    def _is_role_worker(agent, member_dict):
        role = str((member_dict or {}).get("role") or "").lower()
        if role in ("narrator", "monitor"):
            return True
        return bool(ROLE_WORKER_RE.match(str(agent or "")))

    def _extract_frames(self, coord, source, raw_members, board):
        brain_root = os.path.join(DIRS[source], "brain")
        raw_list = []
        # Screenshot: <abs_path> | <caption> in worker posts
        dedup = collections.OrderedDict()
        for m in board:
            if not isinstance(m, dict) or isinstance(m.get("control"), dict):
                continue
            agent = str(m.get("agent") or "")
            who = (raw_members or {}).get(agent)
            if not who or agent == "coordinator" or self.board_names.get(agent) == coord or str(who.get("role") or "").lower() == "coordinator" or self._is_role_worker(agent, who):
                continue
            text = str(m.get("text") or "")
            for match in SHOT_RE.finditer(text):
                p = match.group(1).strip()
                cap = str(match.group(2) or "").strip()[:120]
                dedup.pop(p, None)
                dedup[p] = {
                    "path": p,
                    "seq": int(m.get("seq") or 0),
                    "agent": agent,
                    "caption": cap,
                    "time": str(m.get("time") or ""),
                }
        raw_list = list(dedup.values())[-MAX_POSTED_FRAMES:]

        frames = []
        frame_paths = {}
        seen_ids = set()
        for item in raw_list[-MAX_POSTED_FRAMES:]:
            p = item["path"]
            if not p.startswith("/") or "\x00" in p or "\\" in p or "%" in p:
                continue
            if any(seg in (".", "..") for seg in p.split("/")):
                continue
            ext = os.path.splitext(p)[1].lower()
            if ext not in FRAME_ALLOWED_EXT:
                continue
            safe = within_dir(brain_root, p)
            if not safe or not os.path.isfile(safe):
                continue
            try:
                if os.stat(safe).st_size > BRAIN_MAX_BYTES:
                    continue
            except OSError:
                continue
            fid = "f-" + hashlib.sha256(safe.encode("utf-8")).hexdigest()[:12]
            if fid in seen_ids:
                continue
            seen_ids.add(fid)
            frame_paths[fid] = safe
            url = "/v1/swarms/%s/frames/%s" % (quote(coord, safe=""), quote(fid, safe=""))
            frames.append({
                "id": fid,
                "seq": item["seq"],
                "agent": item["agent"],
                "caption": item["caption"],
                "time": item["time"],
                "url": url,
                "thumbUrl": url + "?thumb=1",
            })
        return frames, frame_paths

    def swarm_frame_file(self, coord, frame_id):
        if not valid_sid(coord) or not frame_id or "/" in frame_id or "\\" in frame_id or "\x00" in frame_id:
            raise KeyError(frame_id)
        with self.lock:
            sw = self.swarms.get(coord)
            if not sw:
                raise KeyError(coord)
            source = sw.get("source") or "cli"
            raw_path = (sw.get("frame_paths") or {}).get(frame_id)
        if not raw_path:
            raise KeyError(frame_id)
        brain_root = os.path.join(DIRS[source], "brain")
        safe = within_dir(brain_root, raw_path)
        if not safe:
            raise ForbiddenError("frame escapes brain directory")
        ext = os.path.splitext(safe)[1].lower()
        content_type = FRAME_ALLOWED_EXT.get(ext)
        if not content_type:
            raise ForbiddenError("unsupported frame extension")
        if not os.path.isfile(safe):
            raise KeyError(frame_id)
        st = os.stat(safe)
        if st.st_size > BRAIN_MAX_BYTES:
            raise BodyTooLarge("frame exceeds 8 MB limit")
        return safe, st, content_type

    def _derive_attention(self, coord, sw, members, board):
        alerts = []
        seen = set()
        raw_members = (sw or {}).get("members") or {}
        head_seq = max((int(p.get("seq") or 0) for p in board if isinstance(p, dict)), default=0)

        def is_monitor(agent):
            m = raw_members.get(agent) or {}
            return str(m.get("role") or "").lower() == "monitor" or bool(MONITOR_NAME_RE.match(str(agent or "")))

        non_role_posts = [
            p for p in board
            if isinstance(p, dict) and not isinstance(p.get("control"), dict)
            and not self._is_role_worker(p.get("agent"), raw_members.get(p.get("agent")))
        ]
        last_non_role = non_role_posts[-1] if non_role_posts else None
        any_working = any(m.get("state") == "working" for m in members if not is_monitor(m.get("name")))
        coord_closed = (
            not any_working
            and last_non_role is not None
            and (last_non_role.get("agent") == "coordinator" or self.board_names.get(last_non_role.get("agent")) == coord)
            and bool(BOARD_DONE.match(str(last_non_role.get("text") or "")))
        )

        # 1) Active @monitor [stall] alert
        mon_stalls = [
            p for p in board
            if isinstance(p, dict) and not isinstance(p.get("control"), dict)
            and is_monitor(p.get("agent")) and STALL_TAG_RE.search(str(p.get("text") or ""))
        ]
        if mon_stalls and not coord_closed and not any_working:
            last_mon = mon_stalls[-1]
            mon_seq = int(last_mon.get("seq") or 0)
            last_nr_seq = int(last_non_role.get("seq") or 0) if last_non_role else 0
            if mon_seq >= last_nr_seq:
                cleaned = STALL_TAG_RE.sub("", str(last_mon.get("text") or "")).strip()
                cleaned = " ".join(cleaned.split())[:200]
                alerts.append({
                    "id": "stall-%d" % mon_seq,
                    "kind": "stall",
                    "severity": "high",
                    "title": "Swarm stalled",
                    "detail": cleaned,
                    "agent": str(last_mon.get("agent") or "monitor"),
                    "seq": mon_seq,
                })
                seen.add(("stall", str(last_mon.get("agent") or "monitor")))

        # 2) Member asking / quota / error states (including coordinator)
        check_list = [("coordinator", coord, "working" if (self.sessions.get(coord) and self.sessions[coord].busy) else "waiting")]
        for m in members:
            if m.get("state") == "killed":
                continue
            check_list.append((m["name"], m.get("conversation"), m.get("state")))

        for name, conv, state in check_list:
            s = self.sessions.get(conv) if conv else None
            if s and s.question and ("asking", name) not in seen:
                alerts.append({
                    "id": "asking-%s" % name,
                    "kind": "asking",
                    "severity": "high",
                    "title": "@%s needs your input" % name,
                    "detail": str(s.question.get("title") or "")[:160],
                    "agent": name,
                    "seq": head_seq,
                })
                seen.add(("asking", name))
            if s and state != "working" and s.db_items:
                last_item = s.db_items[-1]
                if last_item.get("kind") == "error":
                    err_text = str(last_item.get("text") or "").strip()
                    is_quota = bool(QUOTA_RE.search(err_text))
                    kind = "quota" if is_quota else "error"
                    if (kind, name) not in seen:
                        alerts.append({
                            "id": "%s-%s" % (kind, name),
                            "kind": kind,
                            "severity": "high",
                            "title": ("@%s hit quota limit" if is_quota else "@%s hit an error") % name,
                            "detail": err_text[:160],
                            "agent": name,
                            "seq": head_seq,
                        })
                        seen.add((kind, name))

        sev_order = {"high": 0, "medium": 1, "low": 2}
        alerts.sort(key=lambda a: (sev_order.get(a.get("severity"), 2), a.get("id") or ""))
        return alerts

    def scan(self):
        """Refresh session artifacts Antigravity keeps in brain/."""
        for source, root in DIRS.items():
            brain = os.path.join(root, "brain")
            try:
                convs = os.listdir(brain)
            except OSError:
                continue
            for conv in convs:
                if valid_sid(conv):
                    self.scan_session_artifacts(conv, source=source)


class ReadOnly(Exception):
    pass


class ForbiddenError(Exception):
    pass


class BodyTooLarge(Exception):
    pass


class BodyTimeout(Exception):
    pass


SETTINGS_LOCK = threading.Lock()


STORE = Store()
# Groups are shown once STORE exists: showing one resolves its members' models through STORE (a runner with a saved
# group crashed on start when this ran inside Store()).
STORE._load_groups()
ACP = AcpPool(STORE.on_notify, STORE.on_request)


class ClaudePool:
    """One claude-agent-acp process per configured Claude Code account (kept by agyhost.py so it
    outlives a runner restart). Started on first use; stopped independently when its sessions are idle."""

    IDLE = 1800
    WORKTREE_IDLE = 600
    QUIET = 120  # how long its conversations must have been still before a host on the wrong account is restarted

    def __init__(self):
        self.lock = threading.Lock()
        self.by_account = {}
        self.ready = _ClaudeReady(self)

    def get(self, account=None, adopted=False):
        aid = claude_account_by_id(account)["id"]
        with self.lock:
            a = self.by_account.get(aid)
            if a is None or a.stopped:
                a = self.by_account[aid] = Acp(STORE.on_notify, STORE.on_request, cwd=HOME, kind="claude",
                                               account=aid, adopted=adopted)
                a.start()
            a.used = now()
            return a

    def detach_all(self):
        with self.lock:
            items = list(self.by_account.values())
        for a in items:
            a.detach()

    def ready_for(self, account=None):
        aid = claude_account_by_id(account)["id"]
        a = self.by_account.get(aid)
        return a is None or a.ready.is_set()

    def start(self):
        for acc in claude_accounts():
            sock = acp_connect(claude_socket(acc["id"]))
            if sock is not None:  # left running by the previous runner: take it over
                sock.close()
                self.get(acc["id"], adopted=True)
        threading.Thread(target=self._reap, daemon=True).start()

    def _reap(self):
        while True:
            time.sleep(60)
            try:
                with self.lock:
                    items = list(self.by_account.items())
                for aid, a in items:
                    if a is not None and not a.stopped and a.wrong_account() and STORE.claude_idle(self.QUIET, account=aid):
                        # A runner restart takes over the host it finds; one started before the account list changed
                        # stays on the old account until it is started again, which only happens here.
                        log("claude acp on another account, restarting", aid, a.account_dir or "default slot")
                        TELEMETRY.record("claude_account_restart", account=aid)
                        a.restart()
                        continue
                    if a is None or a.stopped or now() - a.used < self.IDLE or not STORE.claude_idle(self.IDLE, account=aid):
                        continue
                    log("claude acp idle, stopping", aid)
                    with self.lock:
                        if self.by_account.get(aid) is a:
                            del self.by_account[aid]
                    a.stop()
            except Exception:
                log("claude reap failed", traceback.format_exc())


class _ClaudeReady:
    def __init__(self, pool):
        self.pool = pool

    def is_set(self):
        return all(a is None or a.ready.is_set() for a in list(self.pool.by_account.values()))


CLAUDE = ClaudePool()
AGY_UPDATER = AgyUpdater()


# --- HTTP -----------------------------------------------------------------------------------


# agy's own settings.json: the keys worth changing from a phone, with the defaults agy documents
# (https://antigravity.google/docs/cli/reference.md). Other keys in the file are left alone.
SETTINGS_FILE = os.path.join(DIRS["cli"], "settings.json")
SETTINGS = [
    {"key": "agentMode", "label": "Agent Mode", "default": "auto", "options": [
        {"value": "", "label": "Default"}, {"value": "accept-edits", "label": "Accept Edits"},
        {"value": "auto", "label": "Auto"}, {"value": "plan", "label": "Plan"}]},
    {"key": "toolPermission", "label": "Tool Permission", "default": "request-review", "options": [
        {"value": "request-review", "label": "Request Review"},
        {"value": "proceed-in-sandbox", "label": "Proceed in Sandbox"},
        {"value": "always-proceed", "label": "Always Proceed"}]},
    {"key": "artifactReviewPolicy", "label": "Plan Review", "default": "asks-for-review", "options": [
        {"value": "asks-for-review", "label": "Ask for Review"}, {"value": "agent-decides", "label": "Agent Decides"},
        {"value": "always-proceed", "label": "Always Proceed"}]},
    {"key": "queuedMessages", "label": "Message While Working", "default": "send-immediately", "options": [
        {"value": "send-immediately", "label": "Steer"}, {"value": "queue", "label": "Queue"}]},
    {"key": "useG1Credits", "label": "Use AI Credits After Quota", "default": False},
    {"key": "allowNonWorkspaceAccess", "label": "Access Outside Workspace", "default": False},
    {"key": "enableTerminalSandbox", "label": "Terminal Sandbox", "default": False},
]


def read_settings_file():
    try:
        with open(SETTINGS_FILE) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def steering():
    """A message sent while the agent works interrupts it (the default here) instead of waiting its turn."""
    return read_settings_file().get("queuedMessages", "send-immediately") != "queue"


def agy_steers():
    """agy's own setting: send-immediately makes a prompt that arrives mid-turn steer that turn."""
    return read_settings_file().get("queuedMessages") == "send-immediately"


def settle_queued_messages():
    """agy defaults to queue while the runner defaults to steer: write the runner's default down so agy agrees."""
    data = read_settings_file()
    if os.path.exists(SETTINGS_FILE) and "queuedMessages" not in data:
        write_settings({"queuedMessages": "send-immediately"})


AGY_CONFIG = os.path.join(HOME, ".gemini", "config", "config.json")


def plugins():
    """Installed agy plugins, read from their folders and agy's config.json (a plugin without an entry is enabled).
    `agy plugin list` gives the same answer but takes 1.3 s, which made the Tools page lag (2026-12-03)."""
    conf = (pluginstats._read_json(AGY_CONFIG, {}) or {}).get("plugins") or {}
    out = []
    for p in sorted(glob.glob(os.path.join(PLUGINS_DIR, "*", "plugin.json"))):
        root = os.path.dirname(p)
        name = os.path.basename(root)
        meta = pluginstats._read_json(p, {}) or {}
        mcp = (pluginstats._read_json(os.path.join(root, "mcp_config.json"), {}) or {}).get("mcpServers") or {}
        out.append({"name": name, "version": meta.get("version") or "",
                    "enabled": (conf.get(name) or {}).get("enabled", True) is not False,
                    "skills": len(glob.glob(os.path.join(root, "skills", "*", "SKILL.md"))), "mcp": len(mcp)})
    return out


def plugins_enabled():
    """{plugin: enabled}."""
    return {p["name"]: p["enabled"] for p in plugins()}


PLUGIN_STATS = pluginstats.PluginStats(os.path.join(STATE, "plugins.db"), list(DIRS.values()), with_db, Msg,
                                       plugins_enabled)


class ConflictError(Exception):
    pass


class Busy(AcpError):
    """Refused for now: the conversation is still at work (a turn, queued input, or a background task holding the
    prompt open). Answered with 503 so the board backs off and tries again instead of failing the turn."""


def set_plugin(name, enabled):
    if not os.path.isfile(os.path.join(PLUGINS_DIR, os.path.basename(name), "plugin.json")):
        raise KeyError(name)
    r = subprocess.run([AGY[0], "plugin", "enable" if enabled else "disable", name], env=ENV, capture_output=True,
                       text=True, timeout=30)
    if r.returncode:
        raise ValueError((r.stderr or r.stdout).strip()[:200])
    log("plugin", name, "enabled" if enabled else "disabled")


REPORTS = os.path.join(STATE, "reports")


def save_report(body):
    """A bug report from the app (BugReport.swift): the screenshot, the app's and its pages' last seconds, what swarmd
    saw (`hub`, added on the way) and the runner's own, all saved in ~/.local/share/agentix/reports/<id>/ with one
    merged timeline (timeline.txt) to read first."""
    try:
        t = float(body.get("t") or now())
    except (TypeError, ValueError):
        t = now()
    device = re.sub(r"[^a-z0-9-]", "", str(body.get("device") or "app").lower())[:20] or "app"
    rid = str(body.get("id") or "") or "%s-%s" % (time.strftime("%Y%m%d-%H%M%S", time.localtime(t)), device)
    rid = re.sub(r"[^A-Za-z0-9_-]", "", rid)[:60]
    folder = os.path.join(REPORTS, rid)
    os.makedirs(folder, exist_ok=True)
    shot = body.pop("screenshot", None)
    if shot:
        try:
            with open(os.path.join(folder, "screenshot.jpg"), "wb") as f:
                f.write(base64.b64decode(shot))
        except (binascii.Error, ValueError):
            pass
    since, until = t - 20, t + 3
    body["runner"] = {
        "pid": os.getpid(), "started": STARTED, "uptime_s": round(now() - STARTED),
        "acp_ready": ACP.ready.is_set(), "boot": EVENTS.boot, "seq": EVENTS.seq, "threads": threading.active_count(),
        "recent": [dict(d, t=round(ts, 3), kind=k) for ts, k, d in list(RECENT) if since <= ts <= until],
        "telemetry": TELEMETRY.query({"since": [str(since)], "until": [str(until)], "limit": ["3000"]}),
    }
    with open(os.path.join(folder, "report.json"), "w") as f:
        json.dump(body, f, ensure_ascii=False, indent=1, default=str)
    with open(os.path.join(folder, "timeline.txt"), "w") as f:
        f.write(report_timeline(body, t))
    log("bug report", rid, (body.get("note") or "")[:80])
    return {"id": rid, "path": folder}


def report_timeline(body, t):
    """Every source of a report on one clock, one event per line, newest last."""
    rows = []

    def add(src, events, keep=lambda e: True):
        for e in events or []:
            if not isinstance(e, dict) or not keep(e):
                continue
            try:
                ts = float(e.get("t"))
            except (TypeError, ValueError):
                continue
            rest = {k: v for k, v in e.items() if k not in ("t", "kind", "src") and v not in (None, "", [], {})}
            rows.append((ts, str(e.get("src") or src), str(e.get("kind")), rest))

    add("app", body.get("app"))
    for page in body.get("web") or []:
        if isinstance(page, dict) and isinstance(page.get("trace"), dict):
            add("web:%s" % page.get("name"), page["trace"].get("events"))
    add("hub", (body.get("hub") or {}).get("events"))
    runner = body.get("runner") or {}
    add("runner", runner.get("recent"))
    # From before this runner started (a restart inside the window), only the stored telemetry has the runner's side.
    started = runner.get("started") or 0
    add("runner", runner.get("telemetry"), lambda e: float(e.get("t") or 0) < started and not re.search(r"/(app|web)$", str(e.get("src"))))
    rows.append((t, "report", "REPORT", {}))
    rows.sort(key=lambda r: r[0])
    head = ["Bug report %s, %s build %s" % (time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t)), body.get("device"),
                                           body.get("build")),
            "Note: %s" % (body.get("note") or "(none)"),
            "Context: %s" % json.dumps(body.get("context") or {}, ensure_ascii=False, default=str),
            "Runner: pid %s, up %ss" % (runner.get("pid"), runner.get("uptime_s")),
            "Files: screenshot.jpg; report.json has everything, each page's layout at the moment under web[].trace.now", ""]
    lines = []
    for ts, src, kind, rest in rows:
        stamp = time.strftime("%H:%M:%S", time.localtime(ts)) + ".%03d" % int((ts % 1) * 1000)
        lines.append("%s %+7.2fs %-14s %-16s %s" % (stamp, ts - t, src[:14], kind[:16],
                                                   json.dumps(rest, ensure_ascii=False, default=str)[:600]))
    return "\n".join(head + lines) + "\n"


def agy_version():
    try:
        return subprocess.run([AGY[0], "--version"], env=ENV, capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def settings():
    data = read_settings_file()
    rows = [dict(d, value=data.get(d["key"], d["default"])) for d in SETTINGS]
    if STORE.models:
        # the runner's own: the model a new conversation starts with.
        rows.insert(0, {"key": "defaultModel", "label": "Default Model", "value": STORE.default_model or "",
                        "options": [{"value": m["id"], "label": m.get("name") or m["id"]} for m in STORE.models]})
    return {"version": agy_version(), "trusted": data.get("trustedWorkspaces") or [], "settings": rows,
            "plugins": plugins()}


def write_settings(body):
    known = {d["key"]: d for d in SETTINGS}
    with SETTINGS_LOCK:
        data = read_settings_file()
        model = body.get("defaultModel")
        if model and model in [m["id"] for m in STORE.models or []]:
            STORE.default_model = model
            _atomic_write_json(MODELS_CACHE, {"models": STORE.models, "model": model})
        for key, value in body.items():
            d = known.get(key)
            if not d:
                continue
            if "options" in d:
                if value not in [o["value"] for o in d["options"]]:
                    raise ValueError("%s: unknown value %r" % (key, value))
            else:
                value = bool(value)
            data[key] = value
        _atomic_write_json(SETTINGS_FILE, data, trailing_newline=True, indent=2, ensure_ascii=False)
    log("settings written", sorted(k for k in body if k in known))


def app_prefs():
    """Cached copy of swarmd's shared app prefs (`app-prefs.json`); swarmd owns validation."""
    try:
        with open(APP_PREFS_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if k != "appearance"} if isinstance(data, dict) else {}


def write_app_prefs(body):
    """Store shared app prefs pushed from swarmd (device-local `appearance` is never persisted)."""
    if not isinstance(body, dict):
        return app_prefs()
    with SETTINGS_LOCK:
        before = app_prefs()
        data = dict(before)
        for key, value in body.items():
            if key != "appearance":
                data[key] = value
        if data == before:
            return data
        _atomic_write_json(APP_PREFS_FILE, data)
    with STORE.lock:
        STORE.list_sent = None
        STORE._emit_list_locked()
    return data


# One view of everything the app lets the user set, for the board's `settings` tool (swarmd carries it here):
# GET /v1/control lists it, POST /v1/control {key, value} changes one.

def control():
    data = settings()
    rows = []
    for r in data["settings"]:
        row = {"key": r["key"], "group": "Agents", "label": r["label"], "value": r["value"]}
        if r.get("options"):
            row["options"] = [o["value"] for o in r["options"]]
        rows.append(row)
    for p in data["plugins"]:
        rows.append({"key": "plugin:%s" % p["name"], "group": "Plugins", "label": p["name"], "value": p["enabled"]})
    for target, label in INSTRUCTION_LABELS:
        rows.append({"key": "instructions:%s" % target, "group": "Instructions",
                     "label": "%s (%s)" % (label, _instruction_file(target)),
                     "value": instructions(target)["text"]})
    for r in rules()["rules"]:
        rows.append({"key": "rule:%s" % r["name"], "group": "Instructions", "label": "Antigravity rule (%s)" % r["trigger"],
                     "value": rule(r["name"])["body"]})
    return {"settings": rows}


def write_control(key, value):
    """Changes one setting the way the app's own control for it does. Returns the row as it is now."""
    key = (key or "").strip()
    if key == "defaultModel":
        if value not in [m["id"] for m in STORE.models or []]:
            raise ValueError("defaultModel must be one of %s" % ", ".join(m["id"] for m in STORE.models or []))
        write_settings({key: value})
    elif key in {d["key"] for d in SETTINGS}:
        write_settings({key: value})
    elif key.startswith("plugin:"):
        set_plugin(key[len("plugin:"):], bool(value))
    elif key == "instructions" or key.startswith("instructions:"):
        target = "gemini" if key == "instructions" else key[len("instructions:"):]
        try:
            write_instructions({"text": value if isinstance(value, str) else ""}, target=target)
        except ValueError as e:
            if str(e).startswith("unknown instructions target"):
                raise KeyError(key)
            raise
        key = "instructions:%s" % target.strip().lower()
    elif key.startswith("rule:"):
        name = key[len("rule:"):]
        if not isinstance(value, str) or not value.strip():
            delete_rule(name)
            return {"key": key, "value": None}
        exists = os.path.isfile(_rule_path(name)[1])
        write_rule(name, {"body": value, "create": not exists})
        key = "rule:%s" % _rule_path(name)[0]
    else:
        raise KeyError(key)
    return next((r for r in control()["settings"] if r["key"] == key), {"key": key, "value": None})


# Global instructions:
# - agentix: ~/AGENTS.md (shared by Antigravity and Claude Code via ~/CLAUDE.md -> AGENTS.md)
# - gemini:  ~/.gemini/AGENTS.md (read only by Antigravity, re-read each turn)
# - claude:  ~/.claude/CLAUDE.md (read only by Claude Code)
INSTRUCTIONS_FILE = os.path.join(HOME, ".gemini", "AGENTS.md")
AGENTIX_INSTRUCTIONS_FILE = os.path.join(HOME, "AGENTS.md")
CLAUDE_INSTRUCTIONS_FILE = os.path.join(HOME, ".claude", "CLAUDE.md")
INSTRUCTIONS_MAX = 24000  # agy truncates a rule file past this many bytes
INSTRUCTION_TARGETS = ("agentix", "gemini", "claude")
INSTRUCTION_LABELS = (
    ("agentix", "Shared instructions for all Agentix agents"),
    ("gemini", "Instructions every Gemini / Antigravity agent reads"),
    ("claude", "Instructions every Claude Code agent reads"),
)


LOCAL_FILE_MAX = 2 * 1024 * 1024
LOCAL_FILE_LIMIT_CAP = 4 * 1024 * 1024
LOCAL_DIR_MAX_ENTRIES = 500
ARCHIVE_MAX_ENTRIES = 500
for _ext, _type in (
    (".heic", "image/heic"), (".heif", "image/heif"), (".webp", "image/webp"), (".avif", "image/avif"),
    (".md", "text/markdown"), (".markdown", "text/markdown"), (".tsv", "text/tab-separated-values"),
    (".jsonl", "application/x-ndjson"), (".ndjson", "application/x-ndjson"),
    (".yaml", "text/yaml"), (".yml", "text/yaml"), (".toml", "application/toml"),
    (".m4a", "audio/mp4"), (".m4v", "video/x-m4v"), (".flac", "audio/flac"), (".aac", "audio/aac"),
    (".docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    (".xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    (".pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
    (".epub", "application/epub+zip"),
):
    mimetypes.add_type(_type, _ext)  # absent from the stdlib table on some Pythons; /v1/fs serves them


def _is_archive_path(path):
    low = path.lower()
    return low.endswith((".zip", ".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz"))


def _legacy_durable_to_artifacts(path):
    """Transparently maps historical ~/durable/... paths to ~/artifacts/... when the legacy path is absent."""
    m = re.match(r"^(/+(?:home|Users)/[^/]+)/durable(?:/(.*))?$", path)
    if not m:
        return None
    rest = m.group(2)
    return "%s/artifacts/%s" % (m.group(1), rest) if rest else "%s/artifacts" % m.group(1)


def _normalize_local_path(raw):
    path = (raw or "").strip()
    if path.lower().startswith("file://"):
        path = unquote(urlparse(path).path)
    if not path:
        raise ValueError("path is required")
    expanded = os.path.expanduser(path)
    resolved = os.path.realpath(expanded)
    if not os.path.exists(resolved):
        alt = _legacy_durable_to_artifacts(expanded)
        if alt and os.path.exists(alt):
            return os.path.realpath(alt)
    return resolved


def _dir_listing(path):
    """Directory entries for `file:///path/to/dir` browsing: folders first, then files by name."""
    entries = []
    truncated = False
    try:
        with os.scandir(path) as it:
            raw_items = []
            for de in it:
                if de.name == ".DS_Store":
                    continue
                try:
                    st = de.stat(follow_symlinks=True)
                    is_dir = os.path.isdir(de.path)
                except OSError:
                    st = None
                    is_dir = False
                raw_items.append((de.name, de.path, is_dir, st))
    except OSError as e:
        raise ValueError(str(e))
    raw_items.sort(key=lambda x: (0 if x[2] else 1, x[0].lower()))
    if len(raw_items) > LOCAL_DIR_MAX_ENTRIES:
        raw_items = raw_items[:LOCAL_DIR_MAX_ENTRIES]
        truncated = True
    for name, full, is_dir, st in raw_items:
        entries.append({
            "name": name,
            "path": full,
            "is_dir": is_dir,
            "size": 0 if is_dir or not st else st.st_size,
            "modified": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(st.st_mtime)) if st else "",
            "mime": "inode/directory" if is_dir else (mimetypes.guess_type(name)[0] or "application/octet-stream"),
        })
    st_dir = os.stat(path)
    return {
        "path": path,
        "name": os.path.basename(path) or "/",
        "size": 0,
        "modified": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(st_dir.st_mtime)),
        "mime": "inode/directory",
        "is_dir": True,
        "binary": False,
        "truncated": False,
        "text": "",
        "entries": entries,
        "entries_truncated": truncated,
    }


def _count_newlines_before(path, byte_offset):
    """Counts newlines before `byte_offset` so chunked views display accurate 1-based line numbers
    for files up to 64 MB; larger files fall back to None."""
    if byte_offset <= 0:
        return 1
    if byte_offset > 64 * 1024 * 1024:
        return None
    count = 1
    remaining = byte_offset
    with open(path, "rb") as f:
        while remaining > 0:
            chunk = f.read(min(1024 * 1024, remaining))
            if not chunk:
                break
            count += chunk.count(b"\n")
            remaining -= len(chunk)
    return count


def local_file(raw, offset=0, limit=None, tail=False):
    """A file or directory anywhere on this machine, read for a `file://` link: directory entries,
    text (with optional chunked offset/limit/tail), or metadata for binary/archive files."""
    path = _normalize_local_path(raw)
    if os.path.isdir(path):
        return _dir_listing(path)
    if not os.path.isfile(path):
        raise KeyError(path)
    size = os.path.getsize(path)
    lim = LOCAL_FILE_MAX if limit is None else max(4096, min(int(limit), LOCAL_FILE_LIMIT_CAP))
    off = max(0, int(offset or 0))
    if tail:
        off = max(0, size - lim)
    elif off > size:
        off = size

    meta = {
        "path": path,
        "name": os.path.basename(path),
        "size": size,
        "modified": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(os.path.getmtime(path))),
        "mime": mimetypes.guess_type(path)[0] or "application/octet-stream",
        "is_dir": False,
        "archive": _is_archive_path(path),
    }

    with open(path, "rb") as f:
        head = f.read(8192)
        if b"\0" in head:
            return {**meta, "binary": True, "truncated": False, "text": "", "offset": 0,
                    "next_offset": 0, "has_prev": False, "has_more": False}
        f.seek(off)
        data = f.read(lim + 1)

    has_more = (off + len(data)) < size or len(data) > lim
    if len(data) > lim:
        data = data[:lim]

    # When starting mid-file (tail or next chunk), advance past a split first line so lines stay whole.
    start_off = off
    if start_off > 0:
        nl = data.find(b"\n")
        if 0 <= nl < len(data) - 1:
            data = data[nl + 1:]
            start_off += nl + 1

    # When more bytes follow, trim a trailing incomplete line so chunk stitching never splits a line.
    if has_more:
        last_nl = data.rfind(b"\n")
        if last_nl > 0:
            data = data[:last_nl + 1]

    next_off = min(size, start_off + len(data))
    has_more = next_off < size
    has_prev = start_off > 0
    truncated = has_prev or has_more
    text = data.decode("utf-8", errors="replace")
    line_start = _count_newlines_before(path, start_off)
    return {
        **meta,
        "binary": False,
        "truncated": truncated,
        "text": text,
        "offset": start_off,
        "next_offset": next_off,
        "has_prev": has_prev,
        "has_more": has_more,
        "line_start": line_start,
    }


def _safe_archive_member(name):
    norm = (name or "").replace("\\", "/").lstrip("/")
    if not norm:
        return None
    parts = [p for p in norm.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        return None
    return "/".join(parts)


def archive_info(raw, member=None):
    """Read-only listing or single-member extraction for .zip / .tar(.gz/.bz2/.xz) archives."""
    path = _normalize_local_path(raw)
    if not os.path.isfile(path) or not _is_archive_path(path):
        raise KeyError(path)
    low = path.lower()
    is_zip = low.endswith(".zip")

    if member:
        target = _safe_archive_member(member)
        if not target:
            raise ValueError("invalid archive member")
        if is_zip:
            with zipfile.ZipFile(path, "r") as zf:
                info = next((i for i in zf.infolist() if _safe_archive_member(i.filename) == target and not i.is_dir()), None)
                if not info:
                    raise KeyError(target)
                with zf.open(info, "r") as f:
                    data = f.read(LOCAL_FILE_MAX + 1)
                size = info.file_size
        else:
            with tarfile.open(path, "r:*") as tf:
                info = next((m for m in tf.getmembers() if _safe_archive_member(m.name) == target and m.isfile()), None)
                if not info:
                    raise KeyError(target)
                f = tf.extractfile(info)
                if f is None:
                    raise KeyError(target)
                data = f.read(LOCAL_FILE_MAX + 1)
                size = info.size
        truncated = len(data) > LOCAL_FILE_MAX
        data = data[:LOCAL_FILE_MAX]
        mime = mimetypes.guess_type(target)[0] or "application/octet-stream"
        binary = b"\0" in data[:8192]
        text = "" if binary else data.decode("utf-8", errors="replace")
        if truncated and not binary:
            text = text[:text.rfind("\n") + 1] or text
        return {
            "path": "%s!/%s" % (path, target),
            "archive_path": path,
            "member": target,
            "name": os.path.basename(target),
            "size": size,
            "mime": mime,
            "binary": binary,
            "truncated": truncated,
            "text": text,
        }

    entries = []
    truncated = False
    if is_zip:
        with zipfile.ZipFile(path, "r") as zf:
            for info in zf.infolist():
                clean = _safe_archive_member(info.filename)
                if not clean or clean.startswith("__MACOSX/") or os.path.basename(clean) == ".DS_Store":
                    continue
                entries.append({
                    "name": os.path.basename(clean),
                    "path": clean,
                    "is_dir": info.is_dir(),
                    "size": info.file_size,
                    "compressed_size": info.compress_size,
                    "mime": "inode/directory" if info.is_dir() else (mimetypes.guess_type(clean)[0] or "application/octet-stream"),
                })
    else:
        with tarfile.open(path, "r:*") as tf:
            for m in tf.getmembers():
                clean = _safe_archive_member(m.name)
                if not clean or os.path.basename(clean) == ".DS_Store":
                    continue
                if not (m.isfile() or m.isdir()):
                    continue
                entries.append({
                    "name": os.path.basename(clean),
                    "path": clean,
                    "is_dir": m.isdir(),
                    "size": 0 if m.isdir() else m.size,
                    "mime": "inode/directory" if m.isdir() else (mimetypes.guess_type(clean)[0] or "application/octet-stream"),
                })
    entries.sort(key=lambda e: (0 if e["is_dir"] else 1, e["path"].lower()))
    if len(entries) > ARCHIVE_MAX_ENTRIES:
        entries = entries[:ARCHIVE_MAX_ENTRIES]
        truncated = True
    return {
        "path": path,
        "name": os.path.basename(path),
        "size": os.path.getsize(path),
        "archive": True,
        "entries": entries,
        "entries_truncated": truncated,
    }


def _instruction_file(target=None):
    name = (target or "gemini").strip().lower()
    if name == "gemini":
        return INSTRUCTIONS_FILE
    if name == "agentix":
        return AGENTIX_INSTRUCTIONS_FILE
    if name == "claude":
        return CLAUDE_INSTRUCTIONS_FILE
    raise ValueError("unknown instructions target: %s (expected agentix, gemini, or claude)" % name)


def _instruction_record(target="gemini"):
    name = (target or "gemini").strip().lower()
    path = _instruction_file(name)
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        text = ""
    return {"target": name, "text": text, "path": path, "max": INSTRUCTIONS_MAX}


def instructions(target=None):
    if target:
        return _instruction_record(target)
    # Default (no target) stays backward-compatible with older apps expecting Gemini's {text, path, max}
    # while also exposing all three targets under `items`.
    items = {name: _instruction_record(name) for name in INSTRUCTION_TARGETS}
    return {**items["gemini"], "items": items}


def write_instructions(body, target=None):
    if not isinstance(body, dict):
        raise ValueError("body must be a JSON object")
    raw_target = target if target is not None else body.get("target")
    if raw_target is not None and not isinstance(raw_target, str):
        raise ValueError("target must be a string")
    name = (raw_target or "gemini").strip().lower()
    path = _instruction_file(name)
    text = body.get("text")
    if not isinstance(text, str):
        raise ValueError("text must be a string")
    text = text.replace("\r\n", "\n")
    if len(text.encode("utf-8")) > INSTRUCTIONS_MAX:
        raise ValueError("instructions are longer than %d bytes" % INSTRUCTIONS_MAX)
    if not text.strip():
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
    else:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = "%s.%d.%s.tmp" % (path, os.getpid(), uuid.uuid4().hex[:8])
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    shared.NUDGE.set()
    log("instructions written", name, len(text))
    return _instruction_record(name)


# Rule files: agy also reads ~/.gemini/config/rules/*.md, but only those whose frontmatter says
# `trigger: always_on` (the other triggers the Antigravity app knows, and files without
# frontmatter, are not loaded by the CLI). They are the user's own files: The runner lists them and
# changes one only when the app asks for that file, never on its own.
RULES_DIR = os.path.join(HOME, ".gemini", "config", "rules")
_FRONTMATTER = re.compile(r"\A---[ \t]*\n(.*?)\n?---[ \t]*(?:\n|\Z)", re.S)


def split_rule(text):
    """(frontmatter lines, trigger, body) of a rule file's text."""
    m = _FRONTMATTER.match(text)
    if not m:
        return [], "", text
    lines = m.group(1).split("\n") if m.group(1).strip() else []
    trigger = ""
    for line in lines:
        key, sep, value = line.partition(":")
        if sep and key.strip() == "trigger":
            trigger = value.strip().strip("'\"")
    return lines, trigger, text[m.end():].lstrip("\n")


def join_rule(lines, trigger, body):
    """The file's text with `trigger` set (or removed when empty), its other keys kept."""
    kept = [l for l in lines if l.partition(":")[0].strip() != "trigger" or not l.partition(":")[1]]
    if trigger:
        kept.insert(0, "trigger: %s" % trigger)
    if not any(l.strip() for l in kept):
        return body
    return "---\n%s\n---\n\n%s" % ("\n".join(kept), body)


def _rule_path(name):
    name = (name or "").strip()
    if not name.lower().endswith(".md"):
        name += ".md"
    if name.startswith(".") or "/" in name or "\\" in name or "\0" in name or len(name) > 120 or name == ".md":
        raise ValueError("invalid rule name")
    return name, os.path.join(RULES_DIR, name)


def _rule_info(name, path, text=None):
    st = os.stat(path)
    if text is None:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    _, trigger, body = split_rule(text)
    info = {"name": name, "trigger": trigger, "size": st.st_size,
            "modified": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(st.st_mtime))}
    return info, body


def rules():
    out = []
    try:
        names = sorted(os.listdir(RULES_DIR), key=str.lower)
    except OSError:
        names = []
    for name in names:
        path = os.path.join(RULES_DIR, name)
        if name.startswith(".") or not name.lower().endswith(".md") or not os.path.isfile(path):
            continue
        try:
            out.append(_rule_info(name, path)[0])
        except OSError:
            continue
    return {"dir": RULES_DIR, "max": INSTRUCTIONS_MAX, "rules": out}


def rule(name):
    name, path = _rule_path(name)
    if not os.path.isfile(path):
        raise KeyError(name)
    info, body = _rule_info(name, path)
    info["body"] = body
    return info


def _write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = "%s.%d.%s.tmp" % (path, os.getpid(), uuid.uuid4().hex[:8])
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def write_rule(name, body):
    """Create (`create: true`, refused if the file exists) or update one rule file. `body` and
    `trigger` are each optional on update; what is left out stays as it is."""
    name, path = _rule_path(name)
    exists = os.path.isfile(path)
    if body.get("create") and exists:
        raise ValueError("%s already exists" % name)
    if not body.get("create") and not exists:
        raise KeyError(name)
    lines, trigger, text = [], "always_on", ""
    if exists:
        with open(path, encoding="utf-8") as f:
            lines, trigger, text = split_rule(f.read())
    if "body" in body:
        if not isinstance(body["body"], str):
            raise ValueError("body must be a string")
        text = body["body"].replace("\r\n", "\n")
    if "trigger" in body:
        trigger = str(body["trigger"] or "").strip()
        if not re.fullmatch(r"[A-Za-z_]*", trigger):
            raise ValueError("invalid trigger")
    out = join_rule(lines, trigger, text)
    if len(out.encode("utf-8")) > INSTRUCTIONS_MAX:
        raise ValueError("rule is longer than %d bytes" % INSTRUCTIONS_MAX)
    _write_text(path, out)
    log("rule written", name, len(out))
    return rule(name)


def delete_rule(name):
    """Moves the file into the runner's own folder rather than unlinking it, so a slip can be undone."""
    name, path = _rule_path(name)
    if not os.path.isfile(path):
        raise KeyError(name)
    trash = os.path.join(STATE, "deleted-rules")
    os.makedirs(trash, exist_ok=True)
    os.replace(path, os.path.join(trash, "%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), name)))
    log("rule deleted", name)
    return rules()


LS_PORT = {}


def language_server(method, body, timeout=20, sid=None, account=None):
    """One call to the language server inside an agy process (Connect JSON over a local port): the
    one serving conversation `sid`, else the home folder's process of `account`. Each account's
    process answers for its own Google account, so quota comes out per account."""
    acp = ACP.for_session(sid) if sid else ACP.get(HOME, account=account)
    pid = acp.pid
    if not acp.alive():
        raise AcpError("agy is not running")
    ports = [LS_PORT[pid]] if pid in LS_PORT else []
    if not ports:
        out = subprocess.run(["lsof", "-nP", "-a", "-p", str(pid), "-iTCP", "-sTCP:LISTEN"], env=ENV,
                             capture_output=True, text=True, timeout=10).stdout
        ports = [int(p) for p in re.findall(r":(\d+) \(LISTEN\)", out)]
    for port in ports:
        req = urllib.request.Request(
            "http://127.0.0.1:%d/exa.language_server_pb.LanguageServerService/%s" % (port, method),
            data=json.dumps(body).encode(), headers={"Content-Type": "application/json", "Connect-Protocol-Version": "1"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 404:  # answered: the port is right, the thing asked for is not there
                LS_PORT[pid] = port
                raise KeyError(method)
            continue
        except (OSError, ValueError):
            continue
        LS_PORT[pid] = port
        return data
    raise AcpError("agy did not answer %s" % method)


def agy_usage(account=None):
    """Quota as agy's /usage panel shows it, for one Antigravity account."""
    data = language_server("RetrieveUserQuotaSummary", {}, account=account).get("response") or {}
    groups = []
    for g in data.get("groups") or []:
        buckets = []
        for b in g.get("buckets") or []:
            try:
                reset = calendar.timegm(time.strptime(b.get("resetTime", ""), "%Y-%m-%dT%H:%M:%SZ"))
            except ValueError:
                reset = None
            buckets.append({"id": b.get("bucketId"), "window": b.get("window"),
                            "remaining": b.get("remainingFraction", 0), "reset": reset})
        models = (g.get("description") or "").split(":", 1)[-1].strip()
        groups.append({"name": g.get("displayName") or "", "models": models, "buckets": buckets})
    return {"groups": groups, "note": data.get("description") or ""}


WINDOW_TITLES = {"weekly": "Week", "5h": "5 Hours"}


def agy_plan(account=None):
    """The Antigravity account's subscription tier from GetUserStatus (e.g. 'Google AI Ultra')."""
    try:
        user = language_server("GetUserStatus", {}, timeout=10, account=account).get("userStatus") or {}
    except (AcpError, KeyError, OSError):
        return None
    tier = (user.get("userTier") or {}).get("name")
    if tier:
        return tier
    return ((user.get("planStatus") or {}).get("planInfo") or {}).get("planName") or None


def antigravity_account(groups, plan=None, name="Antigravity", email=""):
    """agy's groups as one account. Only the Gemini weekly limit ever runs out (the user, 2026-12-02):
    it is the key limit; the 5-hour windows and the Claude and GPT group are folded."""
    limits, note = [], ""
    for g in groups:
        gemini = "gemini" in g["name"].lower()
        group = "Gemini" if gemini else g["name"].replace(" models", "").replace(" Models", "")
        for b in g["buckets"]:
            key = gemini and b.get("window") == "weekly"
            limits.append({"id": b.get("id") or "", "title": "%s, %s" % (group, WINDOW_TITLES.get(b.get("window"), b.get("window") or "")),
                           "remaining": b.get("remaining") or 0, "reset": b.get("reset"), "key": key})
            if key:
                note = ", ".join(m.strip() for m in g["models"].split(",") if not m.strip().startswith("Orchestrator"))
    limits.sort(key=lambda l: not l["key"])
    # The footnote names the account first, as the Claude sections do, then the models the key limit covers.
    return {"name": name, "kind": "antigravity", "email": email, "plan": plan, "limits": limits,
            "note": " · ".join(p for p in (email, note) if p)}


CLAUDE_USAGE = {}
CLAUDE_USAGE_CACHE = os.path.join(STATE, "claude-usage.json")
CLAUDE_USAGE_TTL = 300
CLAUDE_USAGE_429_MIN = 300
CLAUDE_USAGE_429_MAX = 3600
CLAUDE_USAGE_LOCK = threading.Lock()
_CLAUDE_USAGE_LOADED_PATH = None
CLAUDE_PLANS = {"default_claude_max_20x": "Max 20x", "default_claude_max_5x": "Max 5x"}


def _retry_after_seconds(headers):
    if not headers:
        return None
    raw = headers.get("Retry-After")
    if not raw:
        return None
    raw = str(raw).strip()
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        dt = email.utils.parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return max(0.0, dt.timestamp() - time.time())
    except (TypeError, ValueError):
        return None


def _load_claude_usage_locked():
    global _CLAUDE_USAGE_LOADED_PATH
    if _CLAUDE_USAGE_LOADED_PATH == CLAUDE_USAGE_CACHE:
        return
    _CLAUDE_USAGE_LOADED_PATH = CLAUDE_USAGE_CACHE
    try:
        with open(CLAUDE_USAGE_CACHE, encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            for k, v in raw.items():
                if isinstance(v, dict) and k not in CLAUDE_USAGE:
                    CLAUDE_USAGE[k] = v
    except (OSError, ValueError):
        pass


def _save_claude_usage_locked():
    try:
        parent = os.path.dirname(CLAUDE_USAGE_CACHE)
        if parent:
            os.makedirs(parent, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=parent or ".")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(CLAUDE_USAGE, f)
        os.chmod(tmp, 0o600)
        os.replace(tmp, CLAUDE_USAGE_CACHE)
    except OSError:
        pass


def claude_credentials(secure_dir=None):
    """Claude Code's own OAuth login: the macOS keychain item, or ~/.claude/.credentials.json on Linux.
    When `secure_dir` is set (CLAUDE_SECURESTORAGE_CONFIG_DIR), reads that isolated slot instead.
    Claude Code refreshes it whenever it runs, so it is read again on every fetch."""
    raw = None
    if sys.platform == "darwin":
        try:
            svc = claude_keychain_service(secure_dir)
            raw = subprocess.run(["security", "find-generic-password", "-s", svc, "-w"],
                                 capture_output=True, text=True, timeout=10).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            raw = None
    if not raw:
        cred_path = (os.path.join(os.path.expanduser(secure_dir), ".credentials.json")
                     if secure_dir else os.path.expanduser("~/.claude/.credentials.json"))
        try:
            with open(cred_path) as f:
                raw = f.read()
        except OSError:
            return {}
    try:
        return json.loads(raw).get("claudeAiOauth") or {}
    except ValueError:
        return {}


def claude_limits(data):
    """The Claude account's limits from /api/oauth/usage, in percent left. The weekly limit and the
    weekly Fable limit are the ones that run out (the user, 2026-12-02); the rest is folded."""
    limits = []
    for l in data.get("limits") or []:
        kind = l.get("kind") or ""
        used = l.get("percent_precise", l.get("percent"))
        if used is None:
            continue
        model = ((l.get("scope") or {}).get("model") or {}).get("display_name")
        window = "5 Hours" if l.get("group") in ("five_hour", "session") or kind.startswith("five_hour") or kind == "session" else "Week"
        title = "%s, %s" % (model, window) if model else window
        key = kind == "weekly_all" or (kind == "weekly_scoped" and (model or "").lower() == "fable")
        limits.append({"id": kind + (":" + model if model else ""), "title": title,
                       "remaining": max(0.0, 1 - used / 100.0), "reset": iso_time(l.get("resets_at")), "key": key})
    if not any(l["title"] == "5 Hours" for l in limits):
        five = data.get("five_hour")
        if five and five.get("utilization") is not None:
            limits.append({"id": "five_hour", "title": "5 Hours", "remaining": max(0.0, 1 - five["utilization"] / 100.0),
                           "reset": iso_time(five.get("resets_at")), "key": False})
        elif "five_hour" in data:  # null: no 5-hour window is open, all of it is left
            limits.append({"id": "five_hour", "title": "5 Hours", "remaining": 1.0, "reset": None, "key": False})
    limits.sort(key=lambda l: not l["key"])
    return limits


def iso_time(text):
    if not text:
        return None
    try:
        return datetime.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


CLAUDE_RENEW_COOLDOWN = 600  # one renewal attempt per account per 10 min, whatever its outcome
CLAUDE_RENEW_WAIT = 5  # swarmd gives a runner 8 s for /v1/usage; a renewal takes ~11 s on the work Mac
CLAUDE_RENEW = {}
CLAUDE_RENEW_LOCK = threading.Lock()
CLAUDE_RENEWING = "Claude usage unavailable while Claude Code renews its login"
CLAUDE_RENEW_FAILED = "Claude Code login expired and could not be renewed: sign in again (claude auth login)"


def claude_login_expired(creds):
    """The stored access token is past its expiresAt (ms). Claude Code renews it only when it runs, so an
    account nobody used for 8 hours answers /api/oauth/usage with 401 (usage-401, 2026-12-04)."""
    exp = creds.get("expiresAt")
    try:
        return bool(exp) and float(exp) / 1000.0 <= time.time()
    except (TypeError, ValueError):
        return False


def claude_renew_login(acc, stale_access):
    """Has Claude Code itself renew an account's OAuth login. Anthropic rotates the refresh token on every
    renewal, so the runner never posts it: a renewal whose new tokens were not written back would sign the
    account out. `claude -p /usage` is a local command (no model call, no tokens spent) that renews first,
    under Claude Code's own credential-store lock, and writes access token, refresh token and expiry back to
    the keychain slot or .credentials.json. True when the stored access token changed."""
    cmd = [CLAUDE_ENV["CLAUDE_CODE_EXECUTABLE"], "-p", "/usage", "--no-session-persistence",
           "--strict-mcp-config", "--output-format", "json"]
    env = dict(claude_env(acc), ENABLE_CLAUDEAI_MCP_SERVERS="false")
    try:
        r = subprocess.run(cmd, env=env, cwd=HOME, stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, timeout=90)
        detail = "exit %d" % r.returncode
    except (OSError, subprocess.SubprocessError) as e:
        detail = str(e)
    fresh = claude_credentials(acc.get("dir")).get("accessToken") or ""
    ok = bool(fresh) and fresh != stale_access
    log("claude login renewal", acc["id"], "renewed" if ok else "unchanged", detail)
    if ok and r2state.ENABLED and acc.get("dir"):
        threading.Thread(target=r2state.save_folder, args=(acc["dir"],), daemon=True).start()
    return ok


def _save_claude_oauth_dirs():
    """Persist any isolated Claude OAuth credential directories to R2 so rotated refresh tokens survive rebuilds."""
    if not r2state.ENABLED:
        return
    for acc in claude_accounts():
        if not acc.get("token_file") and acc.get("dir") and os.path.isdir(acc["dir"]):
            try:
                r2state.save_folder(acc["dir"])
            except Exception as e:
                log("claude oauth save failed", acc["id"], e)


def _claude_oauth_keepalive():
    """Periodically renew expired interactive OAuth Claude slots and sync them to R2 so refresh tokens never lapse."""
    time.sleep(60)
    while True:
        try:
            for acc in claude_accounts():
                if acc.get("token_file"):
                    continue
                creds = claude_credentials(acc.get("dir"))
                access = creds.get("accessToken") or ""
                if access and creds.get("refreshToken") and claude_login_expired(creds):
                    claude_renew(acc, access)
            _save_claude_oauth_dirs()
        except Exception as e:
            log("claude oauth keepalive failed", e)
        time.sleep(6 * 3600)


def claude_renew(acc, stale_access):
    """Starts a renewal of `acc`'s login unless one is running or one was tried in the last
    CLAUDE_RENEW_COOLDOWN seconds, and waits up to CLAUDE_RENEW_WAIT seconds for it.
    True: renewed. False: failed, or tried recently. None: still running."""
    with CLAUDE_RENEW_LOCK:
        st = CLAUDE_RENEW.get(acc["id"])
        if st and st["thread"].is_alive():
            pass
        elif st and time.time() - st["at"] < CLAUDE_RENEW_COOLDOWN:
            return st["ok"]
        else:
            st = {"at": time.time(), "ok": None}
            def run(st=st):
                st["ok"] = claude_renew_login(acc, stale_access)
            st["thread"] = threading.Thread(target=run, daemon=True, name="claude-renew-%s" % acc["id"])
            CLAUDE_RENEW[acc["id"]] = st
            st["thread"].start()
    st["thread"].join(CLAUDE_RENEW_WAIT)
    return st["ok"]


def claude_account(account=None):
    """One Claude Code account's plan limits, as its own /usage panel reads them.
    An expired login (or a 401) is renewed through Claude Code itself (claude_renew) and fetched again."""
    acc = account or claude_accounts()[0]
    token = claude_token(acc)
    if token:  # a setup-token: nothing to renew
        return claude_usage_fetch(acc, {"accessToken": token})
    creds = claude_credentials(acc.get("dir"))
    access = creds.get("accessToken") or ""
    renewable = bool(access and creds.get("refreshToken"))
    if renewable and claude_login_expired(creds):
        renewed = claude_renew(acc, access)
        creds = claude_credentials(acc.get("dir"))
        if claude_login_expired(creds):
            return claude_usage_fetch(acc, creds, error=CLAUDE_RENEWING if renewed is None else CLAUDE_RENEW_FAILED)
        access = creds.get("accessToken") or ""
    out = claude_usage_fetch(acc, creds)
    if out.get("error") == "Claude usage answered 401" and renewable:
        renewed = claude_renew(acc, access)
        fresh = claude_credentials(acc.get("dir"))
        if (fresh.get("accessToken") or "") not in ("", access):
            return claude_usage_fetch(acc, fresh)
        return claude_usage_fetch(acc, fresh, error=CLAUDE_RENEWING if renewed is None else CLAUDE_RENEW_FAILED)
    return out


def claude_usage_fetch(acc, creds, error=None):
    """/api/oauth/usage for one account's credentials (or `error` without asking Anthropic).
    Cached 5 min and persisted across restarts; respects Retry-After on 429 and falls back to the
    last valid snapshot for the same token when Anthropic rate-limits or errors transiently."""
    aid = acc["id"]
    access = creds.get("accessToken") or ""
    plan = (CLAUDE_PLANS.get(creds.get("rateLimitTier") or "") or
            (creds.get("subscriptionType") or "").title() or None)
    base = {"name": acc.get("usage_name") or acc.get("name") or "Claude", "kind": "claude",
            "email": acc.get("email") or "",
            "plan": plan, "limits": [], "note": acc.get("email") or ""}
    if not access:
        return dict(base, error="Claude Code is not signed in")
    if error:
        return dict(base, error=error)
    fp = hashlib.sha256(access.encode("utf-8")).hexdigest()[:12]

    def snapshot(data, updated, stale=False):
        out = dict(data)
        out["name"] = base["name"]
        out["plan"] = base["plan"] or data.get("plan")
        out["note"] = base["note"] or data.get("note") or ""
        out.pop("error", None)
        out["updated"] = updated
        if stale:
            out["stale"] = True
        else:
            out.pop("stale", None)
        return out

    with CLAUDE_USAGE_LOCK:
        _load_claude_usage_locked()
        now = time.time()
        cached = CLAUDE_USAGE.get(aid)
        if not isinstance(cached, dict) or cached.get("token_fp") != fp:
            cached = None
        last_good = cached.get("data") if cached and isinstance(cached.get("data"), dict) and cached["data"].get("limits") else None
        last_at = float(cached.get("at") or 0) if last_good else 0.0
        if last_good and now - last_at < CLAUDE_USAGE_TTL:
            return snapshot(last_good, last_at)
        if cached and now < float(cached.get("retry_at") or 0):
            if last_good and cached.get("transient"):
                return snapshot(last_good, last_at, stale=True)
            return dict(base, error=cached.get("error") or "Claude usage unavailable")

        req = urllib.request.Request("https://api.anthropic.com/api/oauth/usage", headers={
            "Authorization": "Bearer " + access, "anthropic-beta": "oauth-2025-04-20",
            "User-Agent": "claude-code/agentix-runner"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                limits = claude_limits(json.loads(r.read()))
        except urllib.error.HTTPError as e:
            now = time.time()
            err = "Claude usage answered %d" % e.code
            if e.code == 429:
                ra = _retry_after_seconds(e.headers)
                wait = max(CLAUDE_USAGE_429_MIN, min(ra if ra is not None else CLAUDE_USAGE_429_MIN, CLAUDE_USAGE_429_MAX))
                transient = True
            elif e.code == 403:
                wait, transient = CLAUDE_USAGE_429_MAX, False
            elif e.code == 401:
                wait, transient = 60, False
            elif e.code >= 500:
                wait, transient = 120, True
            else:
                wait, transient = 300, False
            CLAUDE_USAGE[aid] = {"token_fp": fp, "at": last_at, "data": last_good,
                                 "retry_at": now + wait, "error": err, "transient": transient}
            _save_claude_usage_locked()
            if transient and last_good:
                return snapshot(last_good, last_at, stale=True)
            return dict(base, error=err)
        except (OSError, ValueError) as e:
            now = time.time()
            err = "Claude usage unreachable: %s" % e
            CLAUDE_USAGE[aid] = {"token_fp": fp, "at": last_at, "data": last_good,
                                 "retry_at": now + 120, "error": err, "transient": True}
            _save_claude_usage_locked()
            if last_good:
                return snapshot(last_good, last_at, stale=True)
            return dict(base, error=err)

        now = time.time()
        data = dict(base, limits=limits)
        CLAUDE_USAGE[aid] = {"token_fp": fp, "at": now, "data": data, "retry_at": 0, "error": None, "transient": False}
        _save_claude_usage_locked()
        return snapshot(data, now)


def usage():
    """Every plan's limits, one account each (each Claude Code account, then each Antigravity account).
    An Antigravity account's quota comes from its own agy process, which is signed in with that Google
    account, so the two never report each other's numbers."""
    out = [claude_account(a) for a in claude_accounts()]
    for acc in agyaccount.accounts():
        name, email = acc["usage_name"], acc["email"]
        try:
            agy = agy_usage(acc["id"])
            out.append(antigravity_account(agy["groups"], plan=agy_plan(acc["id"]), name=name, email=email))
        except (AcpError, KeyError, OSError) as e:
            out.append({"name": name, "kind": "antigravity", "email": email, "plan": None,
                        "limits": [], "note": email, "error": "Antigravity quota unavailable: %s" % e})
    return {"accounts": out}


def seconds(text):
    try:
        return float((text or "0s").rstrip("s"))
    except ValueError:
        return 0.0


# What a million tokens costs at the vendors' public list prices, in USD, per model family:
# (input, 5-minute cache write, 1-hour cache write, cache read, output). Both engines run on
# subscriptions (Claude Max, Google AI Ultra), so nothing here is a bill: it is what the same tokens
# would have cost on the metered API. Checked 2026-12-04 against
# https://platform.claude.com/docs/en/about-claude/pricing and https://aistudio.google.com/docs/pricing.
# Gemini 4 caches implicitly and is not charged for the write, so its write prices are its input price.
PRICES = {
    "claude-opus-5-5": (4.0, 5.0, 8.0, 0.20, 20.0),
    "claude-opus-5": (5.0, 6.25, 10.0, 0.50, 25.0),
    "claude-sonnet-5-5": (2.0, 2.50, 4.0, 0.10, 10.0),
    "claude-haiku-5-5": (0.10, 0.125, 0.20, 0.01, 0.50),
    "claude-fable-5-2": (8.0, 10.0, 16.0, 0.20, 40.0),
    "gemini-4-neon": (3.0, 3.0, 3.0, 0.15, 15.0),
    "gemini-4-carbon": (4.0, 4.0, 4.0, 0.20, 20.0),
    "gemini-4-hydrogen": (1.5, 1.5, 1.5, 0.075, 7.5),
    "gemini-4-argon": (4.0, 4.0, 4.0, 0.20, 20.0),
}
# Claude Haiku 5.5 is priced by prompt length: a call whose whole prompt (new input, cache writes and
# cache reads together) passes 100K tokens pays five times as much, for that call only.
HAIKU_LONG = (0.50, 0.625, 1.0, 0.05, 2.50)
HAIKU_LONG_FROM = 100_000
# Fast mode (Claude Code's /fast) is twice the standard price on every model that offers it; the cache
# multipliers ride on top, which is what doubling the whole row does.
FAST_FACTOR = 2.0
# What a model calls itself, to the family that is priced: Claude Code's short names, and the Gemini
# Pro models Antigravity orchestrates with (unversioned "gemini-pro-orchestrator" is the current Pro,
# which is Carbon). Effort suffixes (-high, @low) and the [1m] context marker are stripped first.
PRICE_ALIASES = {
    "sonnet": "claude-sonnet-5-5", "opus": "claude-opus-5-5", "haiku": "claude-haiku-5-5",
    "fable": "claude-fable-5-2", "claude-sonnet": "claude-sonnet-5-5", "claude-opus": "claude-opus-5-5",
    "claude-haiku": "claude-haiku-5-5", "claude-fable": "claude-fable-5-2",
    "gemini-pro-orchestrator": "gemini-4-carbon",
    "gemini-pro-orchestrator-neon": "gemini-4-neon",
    "gemini-pro-orchestrator-argon": "gemini-4-argon",
}
PRICE_NAMES = {
    "claude-opus-5-5": "Claude Opus 5.5", "claude-opus-5": "Claude Opus 5",
    "claude-sonnet-5-5": "Claude Sonnet 5.5", "claude-haiku-5-5": "Claude Haiku 5.5",
    "claude-fable-5-2": "Claude Fable 5.2", "gemini-4-neon": "Gemini 4 Neon",
    "gemini-4-carbon": "Gemini 4 Carbon", "gemini-4-hydrogen": "Gemini 4 Hydrogen",
    "gemini-4-argon": "Gemini 4 Argon",
}
COST_NAMES = {"input": "New Input", "cache_write": "Cache Write", "cache_read": "Cache Read", "output": "Output"}


def price_key(model):
    """The priced family a model id or display name belongs to: lowercased and hyphenated, without the
    engine prefix ("antigravity/"), the effort suffix ("-high", "@low") or the [1m] context marker, so
    "Gemini 4 Neon (High)", "gemini-4-neon-high" and "antigravity/gemini-4-neon-xhigh" are one key."""
    s = str(model or "").lower().replace("[1m]", "")
    s = s.split("/")[-1].split("@")[0]
    s = re.sub(r"[^a-z0-9.]+", "-", s).replace(".", "-")
    s = re.sub(r"-+", "-", s).strip("-")
    s = re.sub(r"-(low|medium|high|xhigh|max)$", "", s)
    s = PRICE_ALIASES.get(s, s)
    return s


class Cost:
    """What a conversation's tokens would cost on the metered API, added up call by call. A session
    that changed model midway is priced per call, so each family pays its own rates. A model that is
    not in the table is priced at `fallback` (its engine's default model) and the whole figure is
    marked estimated, so an unknown id reads as about right rather than silently costing nothing."""

    def __init__(self, fallback):
        self.fallback = fallback
        self.by_model = {}
        self.by_kind = dict.fromkeys(COST_NAMES, 0.0)
        self.estimated = False
        self.calls = 0

    def add(self, model, *, input=0, cache_write=0, cache_write_1h=0, cache_read=0, output=0, fast=False):
        """One model call. `cache_write` is the 5-minute cache, `cache_write_1h` the 1-hour one."""
        key = price_key(model)
        known = key in PRICES
        # An unknown id keeps its own row, under the name the engine gave it, so it is visible.
        name = PRICE_NAMES.get(key, key) if known else (str(model).strip() or "Unknown model")
        if not known:
            self.estimated = True
            key = self.fallback
        rates = PRICES[key]
        if key == "claude-haiku-5-5" and input + cache_write + cache_write_1h + cache_read > HAIKU_LONG_FROM:
            rates = HAIKU_LONG
        if fast:
            rates = tuple(r * FAST_FACTOR for r in rates)
        rate_in, rate_5m, rate_1h, rate_read, rate_out = rates
        parts = {
            "input": input * rate_in,
            "cache_write": cache_write * rate_5m + cache_write_1h * rate_1h,
            "cache_read": cache_read * rate_read,
            "output": output * rate_out,
        }
        spent = sum(parts.values()) / 1_000_000
        if spent <= 0:
            return
        self.calls += 1
        row = self.by_model.setdefault(name, {"name": name, "amount": 0.0, "estimated": not known})
        row["amount"] += spent
        for k, v in parts.items():
            self.by_kind[k] += v / 1_000_000

    def result(self):
        """None when nothing was priced, so the app shows a dash instead of a confident $0.00."""
        if not self.calls:
            return None
        models = sorted(self.by_model.values(), key=lambda m: -m["amount"])
        return {"total": round(sum(m["amount"] for m in models), 6),
                "estimated": self.estimated,
                "models": [{"name": m["name"], "amount": round(m["amount"], 6), "estimated": m["estimated"]}
                           for m in models if m["amount"] > 0],
                "groups": [{"key": k, "name": COST_NAMES[k], "amount": round(self.by_kind[k], 6)}
                           for k in COST_NAMES if self.by_kind[k] > 0]}


def session_info(s):
    """What a conversation has cost and holds: times, counts, and (for one agy has loaded) the
    tokens of every model call and what fills the context window now."""
    with STORE.lock:
        s.read_db()
        items = list(s.db_items)
        out = {"id": s.id, "title": s.title, "cwd": s.effective_cwd, "source": s.source, "role": s.role,
               "model": s.effective_model, "updated": s.updated}
    times = [i["ts"] for i in items if i.get("ts")]
    out["created"] = min(times) if times else None
    out["messages"] = sum(1 for i in items if i["kind"] == "user")
    out["steps"] = sum(1 for i in items if i["kind"] == "tool")
    if s.source == "claude":
        out.update(claude_info(s.db_path, s.effective_model))
        return out
    calls = None
    for attempt in range(2):
        try:
            calls = language_server("GetCascadeTrajectoryGeneratorMetadata", {"cascadeId": s.id}, sid=s.id,
                                    timeout=40).get("generatorMetadata") or []
            break
        except KeyError:
            if attempt or s.source != "cli":
                break
            try:
                STORE.ensure_loaded(s)
            except AcpError:
                break
        except AcpError:
            break
    if not calls:
        return out
    total = {"input": 0, "cached": 0, "output": 0, "thinking": 0}
    name = None
    # Gemini bills thinking as output and caches implicitly (no charge for the write), so inputTokens
    # is what was not read from the cache and outputTokens is everything written, thinking included.
    cost = Cost("gemini-4-neon")
    for c in calls:
        m = c.get("chatModel") or {}
        u = m.get("usage") or {}
        out_tokens = int(u.get("outputTokens") or 0)
        thinking = int(u.get("thinkingOutputTokens") or 0)
        # outputTokens counts thinking too; responseOutputTokens is the rest when given.
        reply = int(u["responseOutputTokens"]) if u.get("responseOutputTokens") else max(0, out_tokens - thinking)
        total["input"] += int(u.get("inputTokens") or 0)
        total["cached"] += int(u.get("cacheReadTokens") or 0)
        total["output"] += reply
        total["thinking"] += thinking
        name = m.get("modelDisplayName") or name
        cost.add(m.get("modelDisplayName"), input=int(u.get("inputTokens") or 0),
                 cache_read=int(u.get("cacheReadTokens") or 0), output=max(out_tokens, reply + thinking))
    out.update(calls=len(calls), tokens=total, model_name=name, cost=cost.result(),
               context=context_parts(calls))
    try:
        steps = language_server("GetCascadeTrajectorySteps", {"cascadeId": s.id}, timeout=40,
                                sid=s.id).get("steps") or []
    except (KeyError, AcpError):
        steps = []
    if steps:
        out["time"] = time_parts(steps)
    return out


def claude_info(path, model=None):
    """Tokens, context and where the time went for a Claude Code conversation, from its transcript.
    Claude Code writes one line per content block of a reply, all with the reply's id and usage, and
    stamps each line when it is written, not when the call began. A call starts at the line before its
    first block (your message or a tool's result), so the wait until the first block is written stands
    for the first token (it holds that block's streaming too); from there to its last block is writing.
    A tool runs from the reply that called it to its result; a wait on the board or a timer is not work.
    Gaps over 30 minutes are you, not work."""
    try:
        with open(path, encoding="utf-8") as f:
            lines = [json.loads(line) for line in f if line.strip()]
    except (OSError, ValueError):
        return {}
    calls, order, waits = {}, [], set()
    prev, prev_kind, runs = None, None, 0
    parts = {"first_token": 0.0, "output": 0.0, "tools": 0.0}
    for e in lines:
        if e.get("isSidechain") or e.get("type") not in ("user", "assistant"):
            continue
        ts = stamp_of(e.get("timestamp"))
        msg = e.get("message") or {}
        if e["type"] == "assistant":
            mid = msg.get("id")
            if not mid or not msg.get("usage"):
                continue
            c = calls.get(mid)
            if c is None:
                c = calls[mid] = {"usage": msg["usage"], "model": msg.get("model"), "start": prev, "first": ts, "last": ts}
                order.append(mid)
            else:
                c["usage"], c["last"] = msg["usage"], ts or c["last"]
            for b in msg.get("content") or []:
                if isinstance(b, dict) and b.get("type") == "tool_use" and claude_waits(b.get("name")):
                    waits.add(b.get("id"))
            prev, prev_kind = ts or prev, "assistant"
        else:
            content = msg.get("content")
            results = [b for b in content if isinstance(b, dict) and b.get("type") == "tool_result"] \
                if isinstance(content, list) else []
            result = bool(results)
            waited = result and all(b.get("tool_use_id") in waits for b in results)
            if result and not waited and prev_kind == "assistant" and ts and prev and 0 <= ts - prev < 1800:
                parts["tools"] += ts - prev
            if not result:
                runs += 1
            prev, prev_kind = ts or prev, "user"
    if not calls:
        return {}
    total = {"input": 0, "cached": 0, "output": 0, "thinking": 0}
    # The cost splits the cache apart (a write costs 1.25x or 2x an input token, a read a tenth of
    # one or less); `tokens` keeps counting a write as new input, which is what Cache Hit reads.
    cost = Cost("claude-opus-5-5")
    for mid in order:
        c = calls[mid]
        u = c["usage"]
        total["input"] += int(u.get("input_tokens") or 0) + int(u.get("cache_creation_input_tokens") or 0)
        total["cached"] += int(u.get("cache_read_input_tokens") or 0)
        total["output"] += int(u.get("output_tokens") or 0)
        wrote = u.get("cache_creation") or {}
        write_1h = int(wrote.get("ephemeral_1h_input_tokens") or 0)
        write_5m = int(wrote.get("ephemeral_5m_input_tokens") or 0)
        if not wrote:
            write_5m = int(u.get("cache_creation_input_tokens") or 0)
        cost.add(c.get("model"), input=int(u.get("input_tokens") or 0), cache_write=write_5m,
                 cache_write_1h=write_1h, cache_read=int(u.get("cache_read_input_tokens") or 0),
                 output=int(u.get("output_tokens") or 0), fast=u.get("speed") == "fast")
        if c["start"] and c["first"] and 0 <= c["first"] - c["start"] < 1800:
            parts["first_token"] += c["first"] - c["start"]
        if c["first"] and c["last"]:
            parts["output"] += max(0.0, c["last"] - c["first"])
    last = calls[order[-1]]["usage"]
    used = sum(int(last.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
    window = 1_000_000 if "[1m]" in (model or "") or used > 200_000 else 200_000
    spent = sum(parts.values())
    return {"calls": len(order), "tokens": total, "model_name": calls[order[-1]].get("model"),
            "cost": cost.result(),
            "context": {"used": used, "max": window, "groups": claude_context(lines, used)},
            "time": {"total": spent, "runs": runs,
                     "groups": [{"key": k, "name": TIME_NAMES[k], "seconds": round(v, 1)} for k, v in parts.items() if v >= 0.05]}}


def claude_waits(name):
    """A Claude Code tool that only waits: the board's wait, a scheduled wakeup."""
    name = str(name or "")
    return name.rsplit("__", 1)[-1] == "wait" or name == "ScheduleWakeup"


def claude_context(lines, used):
    """What fills a Claude Code conversation's context, by kind, estimated: the transcript has no
    breakdown. The first call after the last compaction holds the system prompt and tool definitions
    plus the few messages before it (counted at about three characters a token); the rest of the
    last call's input is split among the messages since by their length."""
    start = max((i for i, e in enumerate(lines) if e.get("isCompactSummary")), default=0)
    chars = {"summary": 0, "user": 0, "thinking": 0, "replies": 0, "results": 0}
    base = None

    def size(b):
        t = b.get("type")
        if t == "image":
            return 5000
        if t == "text":
            return len(b.get("text") or "")
        if t == "thinking":
            return len(b.get("thinking") or "")
        if t == "tool_use":
            return len(b.get("name") or "") + len(json.dumps(b.get("input"), ensure_ascii=False))
        if t == "tool_result":
            c = b.get("content")
            return len(c) if isinstance(c, str) else sum(size(x) for x in c or [] if isinstance(x, dict))
        return 0

    for e in lines[start:]:
        if e.get("isSidechain") or e.get("type") not in ("user", "assistant"):
            continue
        msg = e.get("message") or {}
        if e["type"] == "assistant" and base is None and msg.get("usage"):
            u = msg["usage"]
            first = sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
            base = max(0, first - sum(chars.values()) // 3)
        content = msg.get("content")
        for b in content if isinstance(content, list) else [{"type": "text", "text": content or ""}]:
            if not isinstance(b, dict):
                continue
            if e["type"] == "user":
                key = "summary" if e.get("isCompactSummary") else "results" if b.get("type") == "tool_result" else "user"
            else:
                key = "thinking" if b.get("type") == "thinking" else "replies"
            chars[key] += size(b)
    if base is None or used <= 0:
        return []
    base = min(base, used)
    rest, total = used - base, sum(chars.values())
    groups = [{"key": "system", "name": "System and Tools", "tokens": base}]
    for k, n in chars.items():
        if n and total:
            groups.append({"key": k, "name": CONTEXT_NAMES[k], "tokens": round(rest * n / total)})
    return [g for g in groups if g["tokens"] > 0]


def turn_stats(s, step):
    """One turn, from agy's records: the turn is your message at or before step `step` up to your
    next one. Phases: pending (the runner took the message until agy recorded it; known only for the
    newest message since the runner started), preparing (until agy made the first model call), first
    token, working (from the first token to the turn's last step). Each model call: tokens, time to
    first token and streaming time, and the speeds they give: prefill = uncached input tokens over the
    time to first token (which also holds the network and the queue, so it is a lower bound), decode =
    output tokens (thinking included) over the streaming time."""
    calls = language_server("GetCascadeTrajectoryGeneratorMetadata", {"cascadeId": s.id}, sid=s.id,
                            timeout=40).get("generatorMetadata") or []
    steps = language_server("GetCascadeTrajectorySteps", {"cascadeId": s.id}, sid=s.id,
                            timeout=40).get("steps") or []
    kinds = [st.get("type") or "" for st in steps]
    user = next((i for i in range(min(step, len(steps) - 1), -1, -1)
                 if kinds[i] == "CORTEX_STEP_TYPE_USER_INPUT"), None)
    if user is None:
        raise KeyError("turn")
    end = next((i for i in range(user + 1, len(steps)) if kinds[i] == "CORTEX_STEP_TYPE_USER_INPUT"), len(steps))

    def md(i, key):
        return stamp_of((steps[i].get("metadata") or {}).get(key))

    out_calls = []
    for c in calls:
        idx = [int(i) for i in c.get("stepIndices") or []]
        if not idx or not (user < idx[0] < end):
            continue
        m = c.get("chatModel") or {}
        u = m.get("usage") or {}
        ttft = seconds(m.get("timeToFirstToken")) or None
        stream = seconds(m.get("streamingDuration")) or None
        inp, cached = int(u.get("inputTokens") or 0), int(u.get("cacheReadTokens") or 0)
        out, thinking = int(u.get("outputTokens") or 0), int(u.get("thinkingOutputTokens") or 0)
        out_calls.append({
            "step": idx[0], "at": md(idx[0], "createdAt"), "model": m.get("modelDisplayName") or m.get("responseModel"),
            "ttft": ttft, "streaming": stream, "input": inp, "cached": cached, "output": out, "thinking": thinking,
            "prefill": round(inp / ttft) if ttft and inp else None,
            # A stream under a second arrives in a chunk or two: no speed to read from it.
            "decode": round(out / stream) if stream and stream >= 1 and out else None,
        })
    out_calls.sort(key=lambda c: c["step"])
    phases = {}
    took = md(user, "createdAt")
    cached_phase = s.ttft.get(user) or {}
    if cached_phase.get("pendingSecs") is not None:
        phases["pending"] = cached_phase["pendingSecs"]
    if out_calls and took and out_calls[0]["at"] and out_calls[0]["at"] >= took:
        phases["preparing"] = round(out_calls[0]["at"] - took, 3)
    if out_calls and out_calls[0]["ttft"]:
        phases["firstToken"] = out_calls[0]["ttft"]
        first = (out_calls[0]["at"] or 0) + out_calls[0]["ttft"]
        last = max((md(i, "completedAt") or md(i, "createdAt") or 0) for i in range(user, end))
        if out_calls[0]["at"] and last > first:
            phases["working"] = round(last - first, 3)
    return {"step": user, "phases": phases, "calls": out_calls}


CONTEXT_GROUPS = {"TOKEN_TYPE_SYSTEM_PROMPT": "system", "TOKEN_TYPE_TOOLS": "tools", "TOKEN_TYPE_MCP_TOOLS": "tools",
                  "TOKEN_TYPE_SKILLS": "skills", "TOKEN_TYPE_RULES": "rules"}
# In the order the app draws them: what agy sends every call, then the conversation itself.
CONTEXT_NAMES = {"system": "System Prompt", "tools": "Tool Definitions", "skills": "Skills", "rules": "Rules",
                 "summary": "Summary", "user": "Your Messages", "thinking": "Thinking", "replies": "Replies",
                 "results": "Tool Results", "notices": "Notices", "other": "Other"}
TIME_NAMES = {"first_token": "First Token", "thinking": "Thinking", "output": "Writing", "tools": "Tools",
              "retries": "Retries", "other": "Other"}
CONTEXT_MESSAGES = {"USER_INPUT": "user", "PLANNER_RESPONSE": "replies", "GENERIC": "results",
                    "CHECKPOINT": "summary", "SYSTEM_MESSAGE": "notices"}


def context_parts(calls):
    """What fills the context window as of the last model call, by kind. agy breaks it down into
    system prompt, tool definitions, skills, rules and subagents, plus one entry per message
    ("12: PLANNER_RESPONSE"; GENERIC is a tool result, CHECKPOINT the summary left by compacting,
    SYSTEM_MESSAGE what agy and the swarm slip in). A model reply holds its thinking, which the call
    that wrote it reports."""
    window = ((calls[-1].get("chatModel") or {}).get("chatStartMetadata") or {}).get("contextWindowMetadata") or {}
    thought = {}
    for c in calls:
        u = (c.get("chatModel") or {}).get("usage") or {}
        if c.get("stepIndices"):
            thought[int(c["stepIndices"][0])] = int(u.get("thinkingOutputTokens") or 0)
    parts = {}

    def add(key, n):
        if n > 0:
            parts[key] = parts.get(key, 0) + n

    for g in (window.get("tokenBreakdown") or {}).get("groups") or []:
        n = int(g.get("numTokens") or 0)
        if g.get("type") != "TOKEN_TYPE_CHAT_MESSAGES":
            add(CONTEXT_GROUPS.get(g.get("type"), "other"), n)
            continue
        for m in g.get("children") or []:
            k = int(m.get("numTokens") or 0)
            index, _, kind = (m.get("name") or "").partition(": ")
            key = CONTEXT_MESSAGES.get(kind, "other")
            if key == "replies" and index.isdigit():
                t = min(k, thought.get(int(index), 0))
                add("thinking", t)
                k -= t
            add(key, k)
        add("other", n - sum(int(m.get("numTokens") or 0) for m in g.get("children") or []))
    return {"used": int(window.get("estimatedTokensUsed") or 0), "max": int(window.get("maxContextTokens") or 0),
            "groups": [{"key": k, "name": v, "tokens": parts[k]} for k, v in CONTEXT_NAMES.items() if k in parts]}


def stamp_of(text):
    """An RFC 3339 time from agy ("2026-11-22T02:46:21.564485Z") as epoch seconds."""
    if not text:
        return None
    head, _, frac = text.rstrip("Z").partition(".")
    try:
        return calendar.timegm(time.strptime(head, "%Y-%m-%dT%H:%M:%S")) + float("0." + (frac or "0"))
    except ValueError:
        return None


IDLE_GAP = 300  # a pause between steps longer than this is the agent idle (a retry backoff, a crash), not work


def time_parts(steps):
    """Where the agent's working time went: waiting for the first token, thinking, writing, running
    tools, retrying failed model calls (the pause before each of agy's error notices, its backoff
    included), and the rest (the short pauses between other steps of a run). Working time is the time some step
    of a run was busy, plus pauses under IDLE_GAP between them: the time between your messages, a
    wait on the board or a timer (QUIET_TOOLS) and longer silences inside a run are left out. Steps
    with no run (agy's "stream interrupted" notices) are no work at all."""
    runs = {}
    tools = []
    parts = {"first_token": 0.0, "thinking": 0.0, "output": 0.0, "tools": 0.0, "retries": 0.0, "other": 0.0}
    for st in steps:
        md = st.get("metadata") or {}
        created = stamp_of(md.get("createdAt"))
        run = md.get("executionId")
        if created is None or not run:
            continue
        done = stamp_of(md.get("completedAt")) or stamp_of(md.get("finishedGeneratingAt")) or created
        start = stamp_of(md.get("startedAt"))
        if (md.get("toolCall") or {}).get("name") in QUIET_TOOLS:
            done = min(done, start or created)
        kind = st.get("type") or ""
        runs.setdefault(run, []).append((created, max(created, done), kind == "CORTEX_STEP_TYPE_ERROR_MESSAGE"))
        if kind == "CORTEX_STEP_TYPE_PLANNER_RESPONSE":
            end = stamp_of(md.get("finishedGeneratingAt")) or done
            whole = max(0.0, end - created)
            visible = stamp_of(md.get("viewableAt"))
            first = min(whole, max(0.0, visible - created)) if visible else 0.0
            # thinkingDuration runs from the request, so it includes the wait for the first token.
            think = (st.get("plannerResponse") or {}).get("thinkingDuration")
            thinking = min(whole - first, max(0.0, seconds(think) - first)) if think else 0.0
            parts["first_token"] += first
            parts["thinking"] += thinking
            parts["output"] += whole - first - thinking
        elif md.get("source") == "CORTEX_STEP_SOURCE_MODEL" and start is not None and done > start:
            tools.append((start, done))
    # Tools can run side by side: count the time any tool was running once.
    reach = 0.0
    for start, end in sorted(tools):
        parts["tools"] += max(0.0, end - max(start, reach))
        reach = max(reach, end)
    worked = 0.0
    for spans in runs.values():
        spans.sort()
        reach = spans[0][0]
        for start, end, error in spans:
            gained = max(0.0, end - reach) if start - reach < IDLE_GAP else end - start
            worked += gained
            if error:
                parts["retries"] += gained
            reach = max(reach, end)
    parts["other"] = max(0.0, worked - sum(parts.values()))
    return {"total": max(worked, sum(parts.values())), "runs": len(runs),
            "groups": [{"key": k, "name": TIME_NAMES[k], "seconds": round(v, 1)} for k, v in parts.items() if v >= 0.05]}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    server_version = "runner"

    def log_message(self, fmt, *args):
        pass

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        # No gzip: the Tools port proxy forwards Accept-Encoding but drops Content-Encoding,
        # so a compressed body reaches the app as unreadable bytes.
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _bytes(self, code, data, content_type, cache=None, etag=None):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        if cache:
            self.send_header("Cache-Control", cache)
        if etag:
            self.send_header("ETag", etag)
        # No gzip: the Tools port proxy drops Content-Encoding.
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _serve_file(self, safe_path, st, content_type, thumb=False, cache="private, max-age=3600"):
        etag = _file_etag(st, thumb=thumb)
        if _etag_matches(self.headers.get("If-None-Match"), etag):
            self.send_response(304)
            self.send_header("ETag", etag)
            if cache:
                self.send_header("Cache-Control", cache)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        total = st.st_size
        range_hdr = "" if thumb else (self.headers.get("Range") or "").strip()
        if range_hdr.startswith("bytes="):
            spec = range_hdr[6:].split(",", 1)[0].strip()
            start_s, _, end_s = spec.partition("-")
            try:
                if start_s == "" and end_s:
                    suffix = int(end_s)
                    start = max(0, total - suffix)
                    end = total - 1
                else:
                    start = int(start_s)
                    end = int(end_s) if end_s else total - 1
                if total == 0 or start < 0 or start >= total or end < start:
                    self.send_response(416)
                    self.send_header("Content-Range", "bytes */%d" % total)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                end = min(end, total - 1)
                length = end - start + 1
                with open(safe_path, "rb") as f:
                    f.seek(start)
                    data = f.read(length)
                self.send_response(206)
                self.send_header("Content-Type", content_type)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Range", "bytes %d-%d/%d" % (start, start + len(data) - 1, total))
                if cache:
                    self.send_header("Cache-Control", cache)
                if etag:
                    self.send_header("ETag", etag)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            except ValueError:
                pass
        with open(safe_path, "rb") as f:
            data = f.read()
        if thumb:
            data, content_type = _make_thumbnail(safe_path, st, data, content_type)
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Accept-Ranges", "bytes")
        if cache:
            self.send_header("Cache-Control", cache)
        if etag:
            self.send_header("ETag", etag)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _fs(self, raw):
        """GET /v1/fs/<absolute path>: a file on this Mac as it is, so a static page opened in the
        app (through ports.example.com) loads its scripts, styles and images by relative path."""
        raw_path = unquote(raw[len("/v1/fs"):]) or "/"
        path = os.path.realpath(raw_path)
        if not os.path.exists(path):
            alt = _legacy_durable_to_artifacts(raw_path)
            if alt and os.path.exists(alt):
                path = os.path.realpath(alt)
        if os.path.isdir(path):
            if not raw.endswith("/"):
                self.send_response(301)
                self.send_header("Location", raw + "/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            path = os.path.join(path, "index.html")
        if not os.path.isfile(path):
            raise KeyError(path)
        content_type = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in ("application/javascript", "application/json"):
            content_type += "; charset=utf-8"
        return self._serve_file(path, os.stat(path), content_type, cache="no-cache")

    def _raw_body(self, max_bytes=MAX_BODY_BYTES):
        raw_len = self.headers.get("Content-Length")
        if not raw_len:
            return b""
        try:
            n = int(raw_len)
        except ValueError:
            raise ValueError("invalid Content-Length")
        if n < 0:
            raise ValueError("invalid Content-Length")
        if n > max_bytes:
            raise BodyTooLarge("request body too large (max %d bytes)" % max_bytes)
        if not n:
            return b""
        prev_timeout = self.connection.gettimeout()
        self.connection.settimeout(BODY_READ_TIMEOUT)
        try:
            raw = self.rfile.read(n)
        except (socket.timeout, TimeoutError):
            raise BodyTimeout("request body read timed out")
        finally:
            try:
                self.connection.settimeout(prev_timeout)
            except OSError:
                pass
        if len(raw) < n:
            raise ValueError("incomplete request body")
        return raw

    def _body(self):
        raw = self._raw_body(MAX_BODY_BYTES)
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def _timed(self, work):
        t0 = now()
        self.status = None
        try:
            return work()
        finally:
            ms = (now() - t0) * 1000
            path = urlparse(self.path).path
            if not path.endswith("/telemetry"):
                RECENT.append((t0, "http", {"method": self.command, "path": self.path[:160], "status": self.status,
                                            "ms": round(ms, 1)}))
            if not path.endswith("/events") and not path.endswith("/telemetry") and (ms > 1000 or (self.status or 0) >= 500):
                TELEMETRY.record("http_slow", ms=ms, method=self.command, path=re.sub(r"/[0-9a-f-]{36}", "/<id>", path),
                                 status=self.status)

    def send_response(self, code, message=None):
        self.status = code
        super().send_response(code, message)

    def _authorized(self):
        """With RUNNER_TOKEN set: the token as `Authorization: Bearer`, as ?token= (a page or image a web view
        loads), or as the cookie a ?token= request was given (that page's relative scripts, styles and images)."""
        if not TOKEN:
            return True
        self.set_token_cookie = False
        auth = self.headers.get("Authorization") or ""
        if auth.startswith("Bearer ") and hmac.compare_digest(auth[7:].strip().encode(), TOKEN.encode()):
            return True
        given = (parse_qs(urlparse(self.path).query).get("token") or [""])[0]
        if given and hmac.compare_digest(given.encode(), TOKEN.encode()):
            self.set_token_cookie = True
            return True
        for part in (self.headers.get("Cookie") or "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == TOKEN_COOKIE and value and hmac.compare_digest(unquote(value).encode(), TOKEN.encode()):
                return True
        self._json(401, {"error": "unauthorized"})
        return False

    def end_headers(self):
        if getattr(self, "set_token_cookie", False):
            self.set_token_cookie = False
            self.send_header("Set-Cookie", "%s=%s; Path=/; HttpOnly; SameSite=Lax" % (TOKEN_COOKIE, quote(TOKEN, safe="")))
        super().end_headers()

    def do_GET(self):
        return self._timed(self._get) if self._authorized() else None

    def do_POST(self):
        return self._timed(self._post) if self._authorized() else None

    def do_DELETE(self):
        return self._timed(self._delete) if self._authorized() else None

    def _get(self):
        url = urlparse(self.path)
        q = parse_qs(url.query)
        parts = [p for p in url.path.split("/") if p]
        try:
            if url.path.startswith("/v1/fs/"):
                return self._fs(url.path)
            if parts == ["v1", "health"]:
                return self._json(200, {"ok": ACP.ready.is_set(), "boot": EVENTS.boot, "seq": EVENTS.seq})
            if parts == ["v1", "notifications", "state"]:
                return self._json(200, STORE.notification_sync_state())
            if parts == ["v1", "board", "whose"]:
                q = parse_qs(url.query)
                return self._json(200, STORE.whose((q.get("conversation_id") or [None])[0], (q.get("tool_use_id") or [None])[0]))
            if parts == ["v1", "board"]:
                # The board agents' conversations at work now (link.py tells swarmd of the turns it did not start), and
                # the titles their engines or the user gave them.
                return self._json(200, STORE.board_state())
            if parts == ["v1", "sessions"]:
                return self._json(200, {"boot": EVENTS.boot, "seq": EVENTS.seq, "sessions": STORE.list(),
                                        "archived": STORE.archived_list(), "sections": STORE.org["sections"],
                                        "asking": STORE.asking_here(), "appPrefs": app_prefs()})
            if len(parts) == 3 and parts[:2] == ["v1", "sessions"]:
                s = STORE.get(unquote(parts[2]))
                limit_raw = (q.get("limit") or [""])[0].strip()
                limit = None
                if limit_raw:
                    limit = int(limit_raw)
                    if limit <= 0:
                        raise ValueError("limit must be positive")
                before = (q.get("before") or [""])[0].strip() or None
                include_swarm = (q.get("include_swarm") or [""])[0].strip().lower() in ("1", "true", "yes")
                with STORE.lock:
                    s.read_db()
                    detail, has_older, oldest_id = s.page(limit=limit, before=before, include_swarm=include_swarm)
                    return self._json(200, {
                        "boot": EVENTS.boot,
                        "seq": EVENTS.seq,
                        "has_older": has_older,
                        "oldest_id": oldest_id,
                        "session": detail,
                    })
            if parts == ["v1", "plugins", "overview"]:
                return self._json(200, {"plugins": PLUGIN_STATS.overview()})
            if len(parts) == 3 and parts[:2] == ["v1", "plugins"]:
                days = int((q.get("days") or ["7"])[0])
                return self._json(200, PLUGIN_STATS.detail(unquote(parts[2]), max(1, min(days, 90))))
            if len(parts) == 4 and parts[:2] == ["v1", "plugins"] and parts[3] == "calls":
                return self._json(200, {"calls": PLUGIN_STATS.calls(
                    unquote(parts[2]), tool=(q.get("tool") or [""])[0] or None, limit=(q.get("limit") or ["50"])[0],
                    failed=(q.get("failed") or [""])[0] in ("1", "true"))})
            if len(parts) == 4 and parts[:2] == ["v1", "plugins"] and parts[3] == "icon":
                icon = pluginstats.icon_path(unquote(parts[2]))
                if not icon:
                    raise KeyError(parts[2])
                return self._serve_file(icon, os.stat(icon), "image/png", cache="private, max-age=86400")
            if parts == ["v1", "complete", "commands"]:
                sid = (q.get("session") or [""])[0].strip() or None
                folder = (q.get("folder") or [""])[0].strip() or None
                return self._json(200, {"commands": agy_commands(sid, folder)})
            if len(parts) == 3 and parts[:2] == ["v1", "swarms"]:
                coord = unquote(parts[2])
                if not valid_sid(coord):
                    raise KeyError(coord)
                with STORE.lock:
                    if coord not in STORE.swarms and coord in STORE.swarm_of:
                        coord = STORE.swarm_of[coord]
                    cs = STORE.sessions.get(coord)
                    if coord not in STORE.swarms and coord not in STORE.children and \
                            not (isinstance(cs, ClaudeSession) and cs.has_subagents):
                        raise KeyError(coord)
                    sw_detail = STORE.swarm_detail(coord)
                    return self._json(200, {
                        "boot": EVENTS.boot,
                        "seq": EVENTS.seq,
                        "board_has_older": sw_detail["board_has_older"],
                        "board_oldest_seq": sw_detail.get("board_oldest_seq"),
                        "swarm": sw_detail,
                    })
            if len(parts) == 5 and parts[:2] == ["v1", "swarms"] and parts[3] == "frames":
                coord = unquote(parts[2])
                frame_id = unquote(parts[4])
                thumb = (q.get("thumb") or [""])[0].lower() in ("1", "true", "yes")
                safe_path, st, content_type = STORE.swarm_frame_file(coord, frame_id)
                return self._serve_file(safe_path, st, content_type, thumb=thumb, cache="private, max-age=3600")
            if len(parts) == 4 and parts[:2] == ["v1", "sessions"] and parts[3] == "turn":
                return self._json(200, turn_stats(STORE.get(unquote(parts[2])), int((q.get("step") or ["0"])[0])))
            if len(parts) == 4 and parts[:2] == ["v1", "sessions"] and parts[3] == "info":
                return self._json(200, session_info(STORE.get(unquote(parts[2]))))
            if len(parts) == 4 and parts[:2] == ["v1", "sessions"] and parts[3] == "artifacts":
                sid = unquote(parts[2])
                if not valid_sid(sid):
                    raise KeyError(sid)
                arts = STORE.session_artifacts(sid, refresh=True)
                return self._json(200, {"boot": EVENTS.boot, "seq": EVENTS.seq, "session": sid, "artifacts": arts})
            if len(parts) >= 5 and parts[:2] == ["v1", "sessions"] and parts[3] == "artifacts":
                sid = unquote(parts[2])
                return self._json(200, STORE.artifact_detail(sid, parts[4:]))
            if len(parts) >= 5 and parts[:2] == ["v1", "sessions"] and parts[3] == "brain":
                sid = unquote(parts[2])
                thumb = (q.get("thumb") or [""])[0].lower() in ("1", "true", "yes")
                _, safe_path, st, content_type, _ = STORE.resolve_brain_file(sid, parts[4:])
                return self._serve_file(safe_path, st, content_type, thumb=thumb, cache="private, max-age=3600")
            if len(parts) == 5 and parts[:2] == ["v1", "sessions"] and parts[3] == "items":
                item = STORE.get(unquote(parts[2])).full_item(unquote(parts[4]))
                return self._json(200 if item else 404, {"item": item})
            if len(parts) == 6 and parts[:2] == ["v1", "sessions"] and parts[3] == "media":
                s = STORE.get(unquote(parts[2]))
                step_m = re.fullmatch(r"s?(\d+)", unquote(parts[4]))
                idx_s = unquote(parts[5])
                if not step_m or not re.fullmatch(r"\d+", idx_s):
                    return self._json(400, {"error": "invalid media path"})
                thumb = (q.get("thumb") or [""])[0].lower() in ("1", "true", "yes")
                data, mime = s.media_bytes(int(step_m.group(1)), int(idx_s), thumb=thumb)
                return self._bytes(200, data, mime, cache="private, max-age=86400, immutable")
            if len(parts) == 5 and parts[:2] == ["v1", "sessions"] and parts[3] == "uploads":
                s = STORE.get(unquote(parts[2]))
                filename = unquote(parts[4])
                if (not filename or "/" in filename or "\\" in filename or "\x00" in filename
                        or filename in (".", "..") or os.path.basename(filename) != filename):
                    return self._json(400, {"error": "invalid filename"})
                folder = os.path.join(UPLOADS, s.id)
                safe_path = within_dir(folder, os.path.join(folder, filename))
                if not safe_path or not os.path.isfile(safe_path):
                    return self._json(404, {"error": "not found"})
                with open(safe_path, "rb") as f:
                    data = f.read()
                mime = sniff_mime(data, "") or mimetypes.guess_type(filename)[0] or "application/octet-stream"
                return self._bytes(200, data, mime, cache="private, max-age=86400, immutable")
            if parts == ["v1", "telemetry"]:
                return self._json(200, {"events": TELEMETRY.query(q)})
            if parts == ["v1", "telemetry", "summary"]:
                return self._json(200, TELEMETRY.summary(float((q.get("hours") or ["24"])[0])))
            if parts == ["v1", "meta"]:
                return self._json(200, {"models": STORE.models or [], "model": STORE.default_model,
                                        "claudeModels": STORE.claude_models or [], "claudeModel": STORE.claude_default,
                                        "claudeEngines": claude_engines_meta(),
                                        "agyEngines": agy_engines_meta(),
                                        "steering": steering()})
            if parts == ["v1", "control"]:
                return self._json(200, control())
            if parts == ["v1", "usage"]:
                return self._json(200, usage())
            if parts == ["v1", "settings"]:
                return self._json(200, settings())
            if parts == ["v1", "instructions"]:
                return self._json(200, instructions((q.get("target") or [""])[0].strip() or None))
            if parts == ["v1", "rules"]:
                return self._json(200, rules())
            if len(parts) == 3 and parts[:2] == ["v1", "rules"]:
                return self._json(200, rule(unquote(parts[2])))
            if parts == ["v1", "file"]:
                off = int((q.get("offset") or ["0"])[0] or 0)
                lim_raw = (q.get("limit") or [""])[0].strip()
                lim = int(lim_raw) if lim_raw else None
                tail = (q.get("tail") or ["0"])[0].strip().lower() in ("1", "true", "yes")
                return self._json(200, local_file((q.get("path") or [""])[0], offset=off, limit=lim, tail=tail))
            if parts == ["v1", "archive"]:
                member = (q.get("member") or [""])[0].strip() or None
                return self._json(200, archive_info((q.get("path") or [""])[0], member=member))
            if parts == ["v1", "events"]:
                return self._events(int((q.get("since") or ["0"])[0]), (q.get("boot") or [""])[0])
        except ForbiddenError as e:
            return self._json(403, {"error": str(e)})
        except BodyTooLarge as e:
            return self._json(413, {"error": str(e)})
        except KeyError:
            return self._json(404, {"error": "not found"})
        except ValueError as e:
            return self._json(400, {"error": str(e)})
        except AcpError as e:
            return self._json(502, {"error": str(e)})
        except Exception as e:
            log("GET failed", traceback.format_exc())
            return self._json(500, {"error": str(e)})
        self._json(404, {"error": "not found"})

    def _post(self):
        url = urlparse(self.path)
        q = parse_qs(url.query)
        parts = [p for p in url.path.split("/") if p]
        try:
            body = self._body()
            if parts == ["v1", "sessions"]:
                return self._json(200, {"boot": EVENTS.boot, "seq": EVENTS.seq, "sessions": STORE.list(),
                                        "archived": STORE.archived_list(), "sections": STORE.org["sections"],
                                        "asking": STORE.asking_here(), "appPrefs": app_prefs()})
            if len(parts) == 3 and parts[:2] == ["v1", "sessions"]:
                s = STORE.get(unquote(parts[2]))
                limit_raw = (q.get("limit") or [""])[0].strip()
                limit = None
                if limit_raw:
                    limit = int(limit_raw)
                    if limit <= 0:
                        raise ValueError("limit must be positive")
                before = (q.get("before") or [""])[0].strip() or None
                include_swarm = (q.get("include_swarm") or [""])[0].strip().lower() in ("1", "true", "yes")
                with STORE.lock:
                    s.read_db()
                    detail, has_older, oldest_id = s.page(limit=limit, before=before, include_swarm=include_swarm)
                    return self._json(200, {
                        "boot": EVENTS.boot,
                        "seq": EVENTS.seq,
                        "has_older": has_older,
                        "oldest_id": oldest_id,
                        "session": detail,
                    })
            if parts == ["v1", "plugins", "overview"]:
                return self._json(200, {"plugins": PLUGIN_STATS.overview()})
            if len(parts) == 3 and parts[:2] == ["v1", "plugins"]:
                days = int((q.get("days") or ["7"])[0])
                return self._json(200, PLUGIN_STATS.detail(unquote(parts[2]), max(1, min(days, 90))))
            if len(parts) == 4 and parts[:2] == ["v1", "plugins"] and parts[3] == "calls":
                return self._json(200, {"calls": PLUGIN_STATS.calls(
                    unquote(parts[2]), tool=(q.get("tool") or [""])[0] or None, limit=(q.get("limit") or ["50"])[0],
                    failed=(q.get("failed") or [""])[0] in ("1", "true"))})
            if len(parts) == 4 and parts[:2] == ["v1", "plugins"] and parts[3] == "icon":
                icon = pluginstats.icon_path(unquote(parts[2]))
                if not icon:
                    raise KeyError(parts[2])
                return self._serve_file(icon, os.stat(icon), "image/png", cache="private, max-age=86400")
            if parts == ["v1", "complete", "commands"]:
                sid = (q.get("session") or [""])[0].strip() or None
                folder = (q.get("folder") or [""])[0].strip() or None
                return self._json(200, {"commands": agy_commands(sid, folder)})
            if len(parts) == 3 and parts[:2] == ["v1", "swarms"]:
                coord = unquote(parts[2])
                if not valid_sid(coord):
                    raise KeyError(coord)
                with STORE.lock:
                    if coord not in STORE.swarms and coord in STORE.swarm_of:
                        coord = STORE.swarm_of[coord]
                    cs = STORE.sessions.get(coord)
                    if coord not in STORE.swarms and coord not in STORE.children and \
                            not (isinstance(cs, ClaudeSession) and cs.has_subagents):
                        raise KeyError(coord)
                    sw_detail = STORE.swarm_detail(coord)
                    return self._json(200, {
                        "boot": EVENTS.boot,
                        "seq": EVENTS.seq,
                        "board_has_older": sw_detail["board_has_older"],
                        "board_oldest_seq": sw_detail.get("board_oldest_seq"),
                        "swarm": sw_detail,
                    })
            if len(parts) == 5 and parts[:2] == ["v1", "swarms"] and parts[3] == "frames":
                coord = unquote(parts[2])
                frame_id = unquote(parts[4])
                thumb = (q.get("thumb") or [""])[0].lower() in ("1", "true", "yes")
                safe_path, st, content_type = STORE.swarm_frame_file(coord, frame_id)
                return self._serve_file(safe_path, st, content_type, thumb=thumb, cache="private, max-age=3600")
            if len(parts) == 4 and parts[:2] == ["v1", "sessions"] and parts[3] == "turn":
                return self._json(200, turn_stats(STORE.get(unquote(parts[2])), int((q.get("step") or ["0"])[0])))
            if len(parts) == 4 and parts[:2] == ["v1", "sessions"] and parts[3] == "info":
                return self._json(200, session_info(STORE.get(unquote(parts[2]))))
            if len(parts) == 4 and parts[:2] == ["v1", "sessions"] and parts[3] == "artifacts":
                sid = unquote(parts[2])
                if not valid_sid(sid):
                    raise KeyError(sid)
                arts = STORE.session_artifacts(sid, refresh=True)
                return self._json(200, {"boot": EVENTS.boot, "seq": EVENTS.seq, "session": sid, "artifacts": arts})
            if len(parts) >= 5 and parts[:2] == ["v1", "sessions"] and parts[3] == "artifacts":
                sid = unquote(parts[2])
                return self._json(200, STORE.artifact_detail(sid, parts[4:]))
            if len(parts) >= 5 and parts[:2] == ["v1", "sessions"] and parts[3] == "brain":
                sid = unquote(parts[2])
                thumb = (q.get("thumb") or [""])[0].lower() in ("1", "true", "yes")
                _, safe_path, st, content_type, _ = STORE.resolve_brain_file(sid, parts[4:])
                return self._serve_file(safe_path, st, content_type, thumb=thumb, cache="private, max-age=3600")
            if len(parts) == 5 and parts[:2] == ["v1", "sessions"] and parts[3] == "items":
                item = STORE.get(unquote(parts[2])).full_item(unquote(parts[4]))
                return self._json(200 if item else 404, {"item": item})
            if len(parts) == 6 and parts[:2] == ["v1", "sessions"] and parts[3] == "media":
                s = STORE.get(unquote(parts[2]))
                step_m = re.fullmatch(r"s?(\d+)", unquote(parts[4]))
                idx_s = unquote(parts[5])
                if not step_m or not re.fullmatch(r"\d+", idx_s):
                    return self._json(400, {"error": "invalid media path"})
                thumb = (q.get("thumb") or [""])[0].lower() in ("1", "true", "yes")
                data, mime = s.media_bytes(int(step_m.group(1)), int(idx_s), thumb=thumb)
                return self._bytes(200, data, mime, cache="private, max-age=86400, immutable")
            if len(parts) == 5 and parts[:2] == ["v1", "sessions"] and parts[3] == "uploads":
                s = STORE.get(unquote(parts[2]))
                filename = unquote(parts[4])
                if (not filename or "/" in filename or "\\" in filename or "\x00" in filename
                        or filename in (".", "..") or os.path.basename(filename) != filename):
                    return self._json(400, {"error": "invalid filename"})
                folder = os.path.join(UPLOADS, s.id)
                safe_path = within_dir(folder, os.path.join(folder, filename))
                if not safe_path or not os.path.isfile(safe_path):
                    return self._json(404, {"error": "not found"})
                with open(safe_path, "rb") as f:
                    data = f.read()
                mime = sniff_mime(data, "") or mimetypes.guess_type(filename)[0] or "application/octet-stream"
                return self._bytes(200, data, mime, cache="private, max-age=86400, immutable")
            if parts == ["v1", "telemetry"]:
                return self._json(200, {"events": TELEMETRY.query(q)})
            if parts == ["v1", "telemetry", "summary"]:
                return self._json(200, TELEMETRY.summary(float((q.get("hours") or ["24"])[0])))
            if parts == ["v1", "meta"]:
                return self._json(200, {"models": STORE.models or [], "model": STORE.default_model,
                                        "claudeModels": STORE.claude_models or [], "claudeModel": STORE.claude_default,
                                        "claudeEngines": claude_engines_meta(),
                                        "agyEngines": agy_engines_meta(),
                                        "steering": steering()})
            if parts == ["v1", "control"]:
                return self._json(200, control())
            if parts == ["v1", "usage"]:
                return self._json(200, usage())
            if parts == ["v1", "settings"]:
                return self._json(200, settings())
            if parts == ["v1", "instructions"]:
                return self._json(200, instructions((q.get("target") or [""])[0].strip() or None))
            if parts == ["v1", "rules"]:
                return self._json(200, rules())
            if len(parts) == 3 and parts[:2] == ["v1", "rules"]:
                return self._json(200, rule(unquote(parts[2])))
            if parts == ["v1", "file"]:
                off = int((q.get("offset") or ["0"])[0] or 0)
                lim_raw = (q.get("limit") or [""])[0].strip()
                lim = int(lim_raw) if lim_raw else None
                tail = (q.get("tail") or ["0"])[0].strip().lower() in ("1", "true", "yes")
                return self._json(200, local_file((q.get("path") or [""])[0], offset=off, limit=lim, tail=tail))
            if parts == ["v1", "archive"]:
                member = (q.get("member") or [""])[0].strip() or None
                return self._json(200, archive_info((q.get("path") or [""])[0], member=member))
            if parts == ["v1", "events"]:
                return self._events(int((q.get("since") or ["0"])[0]), (q.get("boot") or [""])[0])
        except ForbiddenError as e:
            return self._json(403, {"error": str(e)})
        except BodyTooLarge as e:
            return self._json(413, {"error": str(e)})
        except KeyError:
            return self._json(404, {"error": "not found"})
        except ValueError as e:
            return self._json(400, {"error": str(e)})
        except AcpError as e:
            return self._json(502, {"error": str(e)})
        except Exception as e:
            log("GET failed", traceback.format_exc())
            return self._json(500, {"error": str(e)})
        self._json(404, {"error": "not found"})

    def _post(self):
        url = urlparse(self.path)
        q = parse_qs(url.query)
        parts = [p for p in url.path.split("/") if p]
        try:
            body = self._body()
            if parts == ["v1", "asr", "sessions"]:
                sid = body.get("session_id")
                sr = body.get("sample_rate", body.get("rate", 16000))
                ch = body.get("channels", body.get("channel", 1))
                fmt = str(body.get("format") or "pcm_s16le").strip().lower()
                if fmt not in ("pcm_s16le", "pcm", "raw"):
                    raise ValueError("unsupported audio format: %s" % fmt)
                hotwords = build_asr_hotwords(sid)
                mock_text = _decode_header_text(self.headers.get("X-ASR-Mock-Text"))
                res = ASR.create_session(
                    session_id=sid,
                    hotwords=hotwords,
                    context=build_asr_context(sid),
                    sample_rate=sr,
                    channels=ch,
                    mock_text=mock_text,
                    recording_dir=asr_recording_dir(),
                )
                return self._json(200, res)
            if parts == ["v1", "sessions"]:
                s = STORE.new_session((body.get("text") or "").strip(), body.get("cwd"), body.get("model"),
                                      body.get("attachments"), body.get("engine"), body.get("agent"),
                                      body.get("by"), swarm=body.get("swarm"), worker=bool(body.get("worker")),
                                      title=body.get("title"), pinned=bool(body.get("pinned")),
                                      repo=body.get("repo"))
                return self._json(200, {"session": s.summary()})
            if parts == ["v1", "sections"]:
                if body.get("rename"):
                    STORE.rename_section(body["rename"], body.get("to") or "")
                else:
                    STORE.set_sections(body.get("sections") or [])
                return self._json(200, {"sections": STORE.org["sections"]})
            if len(parts) >= 6 and parts[:2] == ["v1", "sessions"] and parts[3] == "artifacts" and parts[-1] == "feedback":
                sid = unquote(parts[2])
                res = STORE.artifact_feedback(sid, parts[4:-1], body.get("action"), body.get("text"))
                return self._json(200, res)
            if len(parts) == 5 and parts[:2] == ["v1", "sessions"] and parts[3:] == ["notifications", "dismiss"]:
                s = STORE.get(unquote(parts[2]))
                res = STORE.dismiss_notifications(s, device_id=body.get("device_id"))
                return self._json(200, res)
            if len(parts) == 4 and parts[:2] == ["v1", "sessions"]:
                s = STORE.get(unquote(parts[2]))
                if parts[3] == "messages":
                    STORE.mark_board(s.id, body.get("agent"))
                    if (not body.get("agent") and s.id not in STORE.board and s.source in ("cli", "claude")
                            and s.role != "worker" and not s.subagent_of and not os.environ.get("RUNNER_NO_AGY")):
                        eng = getattr(s, "account", "claude-code") if s.source == "claude" else STORE.agy_account_of(s.id)
                        threading.Thread(target=STORE.on_board, args=(s, eng), daemon=True).start()
                    text = (body.get("text") or "").strip()
                    if not text and not body.get("attachments"):
                        return self._json(400, {"error": "text is empty"})
                    if s.archived or s.id in STORE.archive_pending:  # archive only files a conversation away: a message brings it back or cancels a pending archive
                        STORE.organize(s, {"archived": False})
                    item = STORE.send(s, text, body.get("attachments"), bool(body.get("invert")), by=body.get("by"))
                    return self._json(202, {"ok": True, "item": item})
                if parts[3] == "error":
                    text = (body.get("text") or "").strip()
                    if not text:
                        return self._json(400, {"error": "text is empty"})
                    STORE.record_error(s, text)
                    return self._json(200, {"ok": True})
                if parts[3] == "read":
                    res = STORE.mark_read(s, device_id=body.get("device_id"))
                    return self._json(200, res)
                if parts[3] == "organize":
                    deferred = STORE.organize(s, body)
                    return self._json(200, {"ok": True, "archive_pending": True} if deferred else {"ok": True})
                if parts[3] == "cancel":
                    STORE.cancel(s)
                    return self._json(200, {"ok": True})
                if parts[3] == "model":
                    STORE.set_model(s, body.get("model"), engine=body.get("engine"), lazy=bool(body.get("lazy")))
                    return self._json(200, {"ok": True})
            if parts == ["v1", "board"]:
                STORE.show_group(body)
                return self._json(200, {"ok": True})
            if parts == ["v1", "archived"]:
                return self._json(200, {"ok": True, "archived": STORE.archive_known(body.get("sessions"))})
            if parts == ["v1", "board", "names"]:
                STORE.board_directory(body)
                return self._json(200, {"ok": True})
            if parts == ["v1", "progress"]:
                STORE.show_progress(body)
                return self._json(200, {"ok": True})
            if parts == ["v1", "presence"]:
                res = STORE.update_presence(
                    body.get("device_id"),
                    body.get("active_session"),
                    bool(body.get("active")),
                    live_visible=body.get("live_visible"),
                    live_sessions=body.get("live_sessions"),
                )
                return self._json(200, res)
            if parts == ["v1", "reports"]:
                return self._json(200, save_report(body))
            if parts == ["v1", "prefs"]:
                return self._json(200, write_app_prefs(body))
            if parts == ["v1", "control"]:
                return self._json(200, write_control(body.get("key"), body.get("value")))
            if parts == ["v1", "settings"]:
                write_settings(body)
                return self._json(200, settings())
            if parts == ["v1", "instructions"]:
                return self._json(200, write_instructions(body, target=(q.get("target") or [""])[0].strip() or None))
            if len(parts) == 3 and parts[:2] == ["v1", "rules"]:
                return self._json(200, write_rule(unquote(parts[2]), body))
            if len(parts) == 4 and parts[:2] == ["v1", "plugins"] and parts[3] == "check":
                r = PLUGIN_STATS.check(unquote(parts[2]))
                return self._json(200, {"check": r or PLUGIN_STATS.last_check(unquote(parts[2]))})
            if len(parts) == 3 and parts[:2] == ["v1", "plugins"]:
                set_plugin(unquote(parts[2]), bool(body.get("enabled")))
                return self._json(200, {"plugin": PLUGIN_STATS.row(unquote(parts[2]))})
            if len(parts) == 3 and parts[:2] == ["v1", "requests"]:
                STORE.answer(parts[2], body)
                return self._json(200, {"ok": True})
        except ForbiddenError as e:
            return self._json(403, {"error": str(e)})
        except BodyTimeout as e:
            self.close_connection = True
            return self._json(408, {"error": str(e)})
        except BodyTooLarge as e:
            return self._json(413, {"error": str(e)})
        except KeyError:
            return self._json(404, {"error": "not found"})
        except ValueError as e:
            return self._json(400, {"error": str(e)})
        except ReadOnly:
            return self._json(409, {"error": "这个对话是只读的"})
        except Busy as e:
            return self._json(503, {"error": str(e)})
        except ConflictError as e:
            return self._json(409, {"error": str(e)})
        except AcpError as e:
            return self._json(502, {"error": str(e)})
        except Exception as e:
            log("POST failed", traceback.format_exc())
            return self._json(500, {"error": str(e)})
        self._json(404, {"error": "not found"})

    def _delete(self):
        parts = [p for p in urlparse(self.path).path.split("/") if p]
        try:
            if len(parts) == 3 and parts[:2] == ["v1", "rules"]:
                return self._json(200, delete_rule(unquote(parts[2])))
        except KeyError:
            return self._json(404, {"error": "not found"})
        except ValueError as e:
            return self._json(400, {"error": str(e)})
        except Exception as e:
            log("DELETE failed", traceback.format_exc())
            return self._json(500, {"error": str(e)})
        self._json(404, {"error": "not found"})

    def _events(self, since, boot):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        # A client ahead of this log holds another boot's number, whatever boot it names: it reloads.
        if (boot and boot != EVENTS.boot) or since > EVENTS.seq:
            since = -1
        start = now()
        sent, ended = 0, "rotated"
        try:
            self.wfile.write(("retry: 2000\n: %s\n\n" % (" " * 2048)).encode())  # push past proxy buffers
            self.wfile.flush()
            while now() - start < 600:
                if since < 0:
                    batch, head_seq = None, EVENTS.seq
                else:
                    batch, head_seq = EVENTS.since_v(since, 15)
                if batch is None:
                    reset_ev = {"type": "reset", "boot": EVENTS.boot, "seq": EVENTS.seq}
                    if STORE.models:
                        reset_ev["models"] = STORE.models
                    self.wfile.write(("data: %s\n\n" % json.dumps(reset_ev, ensure_ascii=False)).encode())
                    since = head_seq
                elif not batch:
                    self.wfile.write(b": ping\n\n")
                    since = head_seq
                else:
                    for ev in batch:
                        self.wfile.write(("data: %s\n\n" % json.dumps(ev, ensure_ascii=False)).encode())
                    sent += len(batch)
                    since = head_seq
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, socket.timeout, TimeoutError, OSError) as e:
            ended = type(e).__name__
        TELEMETRY.record("sse_end", ms=(now() - start) * 1000, ended=ended, events=sent)


def raise_open_files():
    """Lift the soft limit on open files to the hard one. launchd starts the runner on a Mac with 256, which every
    open stream, socket, ACP pipe and conversation file shares; on 2026-12-03 an app reconnecting in a loop used them
    up for 25 minutes, and with no file left the runner could not say whose a board call was, so new agents' first
    calls went to stray outside agents (posas). macOS refuses more than OPEN_MAX (10240) per process."""
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    want = min(hard if hard != resource.RLIM_INFINITY else 1 << 20, 10240 if sys.platform == "darwin" else 1 << 20)
    if soft < want:
        with contextlib.suppress(ValueError, OSError):
            resource.setrlimit(resource.RLIMIT_NOFILE, (want, hard))


_SHUTDOWN_LOCK = threading.Lock()
_SHUTDOWN_STARTED = False
_RUNNER_LOCK_FD = None


def _acquire_runner_lock(timeout=3.0):
    """Hold an exclusive lock for this runner port before touching agyhost sockets, R2 state, or swarmd.
    Opened with Python's default O_CLOEXEC so child agyhost and service processes never inherit it."""
    if os.environ.get("RUNNER_NO_AGY"):
        return None
    os.makedirs(STATE, exist_ok=True)
    name = "runner.lock" if PORT == 41120 else "runner-%d.lock" % PORT
    lock_path = os.path.join(STATE, name)
    fd = open(lock_path, "a+")
    deadline = time.monotonic() + timeout
    while True:
        try:
            fcntl.flock(fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            fd.seek(0)
            fd.truncate()
            fd.write("%d\n" % os.getpid())
            fd.flush()
            return fd
        except OSError:
            if time.monotonic() >= deadline:
                fd.close()
                return False
            time.sleep(0.2)


def _bind_http_server(timeout=3.0):
    """Bind 127.0.0.1:PORT before touching engine hosts, retrying briefly if an exiting runner is finishing."""
    ThreadingHTTPServer.daemon_threads = True
    # The default listen queue is 5. On macOS a connect beyond a full queue is answered with a reset at once, so a
    # moment where the accept loop waits for the GIL while a dozen turns poll at once killed link turns with
    # ECONNRESET (2026-12-02). 128 is the system's cap (kern.ipc.somaxconn).
    ThreadingHTTPServer.request_queue_size = 128
    deadline = time.monotonic() + timeout
    while True:
        try:
            return ThreadingHTTPServer((HOST, PORT), Handler)
        except OSError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.2)


def _begin_shutdown(reason, full):
    """Gracefully exit the runner while keeping agyhost and running engine turns alive.
    `full=False` (SIGUSR1, in-place restart via install.sh) leaves services running;
    `full=True` (SIGTERM, container stop) stops services and flushes state."""
    global _SHUTDOWN_STARTED
    with _SHUTDOWN_LOCK:
        if _SHUTDOWN_STARTED:
            return
        _SHUTDOWN_STARTED = True

    def run():
        log(reason + ": detaching engine hosts" + (" and flushing state" if full else " (in-place restart)"))
        ACP.detach_all()
        CLAUDE.detach_all()
        with contextlib.suppress(Exception):
            TELEMETRY.flush()
        if r2state.ENABLED:
            if full:
                r2state.run_before_exit()
                r2state.flush(90)
            else:
                r2state.abort_waits()
                r2state.flush(8)
        os._exit(0)

    threading.Thread(target=run, daemon=False).start()


def main():
    global _RUNNER_LOCK_FD
    log("runner starting on", "%s:%d" % (HOST, PORT))
    raise_open_files()
    os.makedirs(STATE, exist_ok=True)
    # Acquire single-instance ownership and bind our HTTP port BEFORE touching agyhost sockets, R2 state,
    # or swarmd so an overlapping start can never displace a live runner or disturb running engine hosts.
    lock_fd = _acquire_runner_lock()
    if lock_fd is False:
        log("another runner holds the runner lock for port %d; exiting before touching engine hosts" % PORT)
        sys.exit(1)
    _RUNNER_LOCK_FD = lock_fd
    try:
        server = _bind_http_server()
    except OSError as e:
        log("could not bind %s:%d (%s); exiting before touching engine hosts" % (HOST, PORT, e))
        sys.exit(1)
    signal.signal(signal.SIGTERM, lambda *_: _begin_shutdown("SIGTERM", full=True))
    if hasattr(signal, "SIGUSR1"):
        signal.signal(signal.SIGUSR1, lambda *_: _begin_shutdown("SIGUSR1", full=False))
    if not os.environ.get("RUNNER_NO_AGY"):  # a second copy for reading only, when testing
        settle_queued_messages()
        ACP.start()
        ACP.get(HOME)  # warm: new chats without a folder and the quota come from here
        CLAUDE.start()
        threading.Thread(target=STORE._release_loop, daemon=True).start()
        AGY_LOG.start()
        AGY_UPDATER.start()
    threading.Thread(target=STORE.pump, daemon=True).start()
    PLUGIN_STATS.start()
    if not os.environ.get("RUNNER_NO_AGY"):
        r2state.BEFORE_EXIT.append(_save_claude_oauth_dirs)
        r2state.start(STORE, register_signal=False)
        link.start()
        shared.start()
        threading.Thread(target=_claude_oauth_keepalive, daemon=True, name="claude-oauth-keepalive").start()
    server.serve_forever()


if __name__ == "__main__":
    main()
