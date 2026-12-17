"""Whether a conversation's folder holds work that is not on GitHub yet: changed tracked files, or
commits that are not on origin. The runner works it out after a turn ends and every few minutes
while the list is open; the app shows it on the conversation. Nothing is ever said to the agent."""
import os
import subprocess
import threading
import time

TTL = 120  # seconds a verdict stands before a summary asks for a fresh one
GIT_TIMEOUT = 15


def check(cwd):
    """None when `cwd` is not inside a git work tree with an `origin` remote, or when nothing is
    unsynced; otherwise {"dirty": changed tracked files, "ahead": commits not on origin, "branch"}.
    Untracked files do not count. A detached HEAD (an `rc` snapshot) counts no commits."""
    if not cwd:
        return None
    cwd = os.path.expanduser(cwd)
    if not os.path.isdir(cwd):
        return None

    def git(*args):
        r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=GIT_TIMEOUT)
        return r.stdout.strip() if r.returncode == 0 else None

    try:
        if git("rev-parse", "--is-inside-work-tree") != "true":
            return None
        if git("remote", "get-url", "origin") is None:
            return None
        status = git("status", "--porcelain", "--untracked-files=no")
        if status is None:
            return None
        dirty = len([line for line in status.splitlines() if line.strip()])
        branch = git("symbolic-ref", "-q", "--short", "HEAD")
        ahead = 0
        if branch:
            upstream = git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
            if upstream:
                ahead = int(git("rev-list", "--count", f"{upstream}..HEAD") or 0)
            else:
                ahead = int(git("rev-list", "--count", "HEAD") or 0)  # a branch origin has never seen
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None
    if not dirty and not ahead:
        return None
    return {"dirty": dirty, "ahead": ahead, "branch": branch or ""}


class Cache:
    """Verdicts by folder, refreshed in the background so a summary never waits on git.
    `on_change(cwd)` is called (off the lock) when a folder's verdict changes."""

    def __init__(self, on_change=None, ttl=TTL, checker=check):
        self.lock = threading.Lock()
        self.by_dir = {}  # cwd -> (verdict, checked_at monotonic)
        self.inflight = set()
        self.on_change = on_change
        self.ttl = ttl
        self.checker = checker

    def get(self, cwd):
        """The last verdict for `cwd` (None when unknown or clean); starts a refresh when stale."""
        if not cwd:
            return None
        with self.lock:
            v = self.by_dir.get(cwd)
            if (v is None or time.monotonic() - v[1] > self.ttl) and cwd not in self.inflight:
                self._start(cwd)
        return v[0] if v else None

    def refresh(self, cwd):
        """Check `cwd` again now (a turn just ended there)."""
        if not cwd:
            return
        with self.lock:
            if cwd not in self.inflight:
                self._start(cwd)

    def _start(self, cwd):
        self.inflight.add(cwd)
        threading.Thread(target=self._run, args=(cwd,), name="gitsync", daemon=True).start()

    def _run(self, cwd):
        try:
            verdict = self.checker(cwd)
        except Exception:
            verdict = None
        with self.lock:
            old = self.by_dir.get(cwd)
            self.by_dir[cwd] = (verdict, time.monotonic())
            self.inflight.discard(cwd)
        if self.on_change and (old is None or old[0] != verdict):
            try:
                self.on_change(cwd)
            except Exception:
                pass
