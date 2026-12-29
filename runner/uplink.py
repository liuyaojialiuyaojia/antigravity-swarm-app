#!/usr/bin/env python3
"""Copy this machine's conversations to swarmd, the cloud side of Agentix.

    uplink.py <machine-name> [--dry]

Reads every conversation the way the runner does (it imports the runner for that, without starting it, so
the running the runner is left alone) and pushes each one's summary and slim transcript items to
<hub>/sync. A conversation whose files have not changed since it was pushed
is skipped, and of one that changed only the items that are new or different are sent (SENT remembers a
digest of each item pushed); the whole conversation goes again only when swarmd's copy does not match what
SENT says it holds. `--dry` only counts.

The key is the one line in ~/.config/agentix/runner.key.
"""

import json
import os
import sys
import zlib

import runner  # noqa: E402
import shared  # noqa: E402

CHUNK = 256 * 1024  # UTF-8 bytes of items, except for a single larger item
ITEM_MAX = 900_000  # swarmd stores one item in one row, which SQLite there caps at 2 MB
SENT = os.path.join(runner.STATE, "uplink-sent.json")  # conversation -> {item id: digest} as swarmd holds it


def call(method, path, body=None):
    return shared.swarmd(path, body, method=method, timeout=120, retries=4)


def stamp_of(s):
    """Changes whenever the conversation's files or what the user did to it in the app change.

    An empty -wal file counts as none: SQLite creates and removes one whenever anyone opens the database to
    read it, which changed the stamps of some 130 untouched agy conversations a round (2026-12-02)."""
    parts = []
    for p in (getattr(s, "db_path", None), (getattr(s, "db_path", None) or "") + "-wal", getattr(s, "path", None)):
        try:
            st = os.stat(p)
            parts.append("%d:%d" % (st.st_mtime, st.st_size) if st.st_size else "-")
        except (OSError, TypeError):
            parts.append("-")
    visual_mine = {k: v for k, v in (s.mine or {}).items() if k in ("title", "shape", "face", "color")}
    mine = json.dumps([visual_mine, runner.STORE.session_notify_fields(s.id, 0)[1:]], sort_keys=True, ensure_ascii=False)
    # Refresh unchanged offline mirrors once when the transcript projection changes.
    return "chat-v2:" + "|".join(parts) + "|" + mine


def load_sent():
    try:
        with open(SENT) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_sent(sent):
    with open(SENT + ".tmp", "w") as f:
        json.dump(sent, f, separators=(",", ":"))
    os.replace(SENT + ".tmp", SENT)


def to_send(items, before, held, *, can_remove=False):
    """The items to push and whether they start the conversation over.

    `before` is what SENT says swarmd holds ({id: digest}), `held` how many items swarmd says it has. When they
    agree, send a delta. Older hubs cannot drop obsolete ids without a full replacement."""
    digests = {str(it["id"]): d for it, d in items}
    if before is not None and held == len(before) and (can_remove or before.keys() <= digests.keys()):
        return [it for it, d in items if before.get(str(it["id"])) != d], False, digests
    return [it for it, _ in items], True, digests


def batches(items):
    run, size = [], 0
    for it in items:
        cost = len(json.dumps(it, ensure_ascii=False).encode()) + 2
        if run and size + cost > CHUNK:
            yield run
            run, size = [], 0
        run.append(it)
        size += cost
    yield run  # even an empty delta commits a new stamp and any removals


def main():
    machine = sys.argv[1]
    dry = "--dry" in sys.argv
    store = runner.STORE
    store.catalog()
    store.scan()
    manifest = {"stamps": {}, "counts": {}} if dry else call("GET", "manifest")
    have, counts = manifest["stamps"], manifest.get("counts") or {}
    sent = load_sent()
    # Saved atomically with the digests. A partially committed upload can have
    # the right item count but different contents, so also check its stamp.
    stamps = sent.setdefault("_stamps", {})
    sessions = sorted(store.sessions.values(), key=lambda s: -(s.updated or 0))
    print(len(sessions), "conversations here,", len(have), "in swarmd", flush=True)
    total = {"pushed": 0, "whole": 0, "skipped": 0, "items": 0, "characters": 0, "cut": 0, "failed": 0}
    for n, s in enumerate(sessions):
        try:
            stamp = stamp_of(s)
            remote = have.get(s.id)
            before = sent.get(s.id)
            known = stamps.get(s.id, remote) == remote
            if known and remote == stamp and (before is None or counts.get(s.id, 0) == len(before)):
                total["skipped"] += 1
                continue
            with store.lock:
                s.read_db()
                detail = s.detail()
                summary = s.summary()
            items = detail.pop("items")
            if not summary.get("updated"):
                summary["updated"] = detail["updated"] = max([it.get("ts") or 0 for it in items] or [0])
            checksums = []
            lengths = {}
            for it in items:
                text = json.dumps(it, ensure_ascii=False)
                if len(text) > ITEM_MAX:
                    total["cut"] += 1
                    it = {k: v for k, v in it.items() if k in ("id", "ord", "ts", "kind")}
                    it["text"] = "（这一条太长，没有存进中心：%d 字）" % len(text)
                    text = json.dumps(it, ensure_ascii=False)
                checksums.append((it, zlib.crc32(text.encode())))
                lengths[str(it["id"])] = len(text)
            if not remote or not known:
                before = None  # missing, interrupted or replaced since the last sync
            items, first, digests = to_send(checksums, before, counts.get(s.id),
                                            can_remove=manifest.get("removeItems", False))
            removed = [] if first else sorted(before.keys() - digests.keys())
            runs = list(batches(items))
            total["characters"] += sum(lengths[str(it["id"])] for it in items)
            total["items"] += len(items)
            if not dry:
                for i, run in enumerate(runs):
                    last = i == len(runs) - 1
                    payload = {"machine": machine, "id": s.id, "summary": summary, "detail": detail,
                               "stamp": stamp if last else "", "first": first and i == 0, "items": run}
                    if last and removed:
                        payload["remove"] = removed
                    result = call("POST", "session", payload)
                if result["items"] != len(digests):
                    sent.pop(s.id, None)
                    stamps[s.id] = ""  # force a rebuild even if the remote stamp was committed
                    raise ValueError("mirror item count mismatch")
                sent[s.id] = digests
                stamps[s.id] = stamp
            total["pushed"] += 1
            total["whole"] += first
            # A conversation read here is not needed again: let go of its steps so memory stays flat.
            s.steps.clear() if hasattr(s, "steps") else None
            s.db_items = []
            s.db_stamp = None
        except Exception as e:
            total["failed"] += 1
            print("failed", s.id, type(e).__name__, e, flush=True)
        if n % 25 == 24:
            print(n + 1, total, flush=True)
            dry or save_sent(sent)
    dry or save_sent(sent)
    print("done", total, flush=True)


if __name__ == "__main__":
    main()
