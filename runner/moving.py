"""Packing and unpacking Claude Code and Antigravity conversations for R2 state persistence.

Claude Code keeps a conversation in ~/.claude/projects/<folder>/<id>.jsonl, plus a folder of the same name for its
subagents and large tool results. The archive is a gzipped tar: meta.json, transcript.jsonl and extra/<path>.
Antigravity keeps a conversation in ~/.gemini/antigravity-cli: conversations/<id>.db (SQLite), brain/<id>/ and
annotations/<id>.pbtxt.
"""

import io
import json
import os
import re
import tarfile


def pack(transcript, folder, meta):
    """The archive of one conversation: its transcript file, its folder (if any) and `meta`."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz", compresslevel=6) as tar:
        data = json.dumps(meta, ensure_ascii=False).encode()
        info = tarfile.TarInfo("meta.json")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
        tar.add(transcript, arcname="transcript.jsonl", recursive=False)
        if folder and os.path.isdir(folder):
            for root, _, files in os.walk(folder):
                for name in files:
                    path = os.path.join(root, name)
                    if os.path.isfile(path) and not os.path.islink(path):
                        tar.add(path, arcname="extra/" + os.path.relpath(path, folder), recursive=False)
    return out.getvalue()


def recwd(data, old, new):
    """Transcript lines say where they ran (`"cwd":"..."`): those under `old` now say `new`. Nothing else changes, so
    paths the conversation talked about stay as they were said."""
    if not old or old == new:
        return data
    o, n = json.dumps(old)[1:-1].encode(), json.dumps(new)[1:-1].encode()
    return re.sub(rb'("cwd":\s*")' + re.escape(o) + rb'(?=["/])', lambda m: m.group(1) + n, data)


def unpack(blob, project_dir, sid, new_cwd):
    """Writes a conversation's archive under `project_dir` (the folder's Claude Code project folder) as `sid`.
    Returns its meta. Nothing is written when the archive is not one."""
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
        members = {m.name: m for m in tar.getmembers() if m.isfile()}
        if "meta.json" not in members or "transcript.jsonl" not in members:
            raise ValueError("not a conversation archive")
        meta = json.loads(tar.extractfile(members["meta.json"]).read())
        if meta.get("session_id") != sid:
            raise ValueError("the archive is conversation %s, not %s" % (meta.get("session_id"), sid))
        old = meta.get("cwd")
        os.makedirs(project_dir, exist_ok=True)
        folder = os.path.join(project_dir, sid)
        for name, m in members.items():
            if not name.startswith("extra/"):
                continue
            rel = os.path.normpath(name[len("extra/"):])
            if rel.startswith("..") or os.path.isabs(rel):
                continue
            path = os.path.join(folder, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            data = tar.extractfile(m).read()
            with open(path, "wb") as f:
                f.write(recwd(data, old, new_cwd) if name.endswith(".jsonl") else data)
        transcript = recwd(tar.extractfile(members["transcript.jsonl"]).read(), old, new_cwd)
        path = os.path.join(project_dir, sid + ".jsonl")
        tmp = path + ".moving"
        with open(tmp, "wb") as f:
            f.write(transcript)
        os.replace(tmp, path)
    return meta


def read_meta(blob):
    """The meta.json of an archive made here."""
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
        return json.loads(tar.extractfile("meta.json").read())


def _add_bytes(tar, name, data):
    info = tarfile.TarInfo(name)
    info.size = len(data)
    tar.addfile(info, io.BytesIO(data))


def _add_tree(tar, folder, prefix):
    if folder and os.path.isdir(folder):
        for root, _, files in os.walk(folder):
            for name in files:
                path = os.path.join(root, name)
                if os.path.isfile(path) and not os.path.islink(path):
                    tar.add(path, arcname=prefix + os.path.relpath(path, folder), recursive=False)


def _safe_rel(name, prefix):
    rel = os.path.normpath(name[len(prefix):])
    return None if rel.startswith("..") or os.path.isabs(rel) else rel


def pack_agy(root, sid, meta):
    import sqlite3
    import tempfile
    out = io.BytesIO()
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, "agy.db")
        src = sqlite3.connect("file:%s?mode=ro" % os.path.join(root, "conversations", sid + ".db"), uri=True)
        dst = sqlite3.connect(copy)
        try:
            src.backup(dst)  # a consistent copy, WAL included, while agy may hold the database open
        finally:
            dst.close()
            src.close()
        with tarfile.open(fileobj=out, mode="w:gz", compresslevel=6) as tar:
            _add_bytes(tar, "meta.json", json.dumps(dict(meta, engine="antigravity"), ensure_ascii=False).encode())
            tar.add(copy, arcname="agy.db", recursive=False)
            ann = os.path.join(root, "annotations", sid + ".pbtxt")
            if os.path.isfile(ann):
                tar.add(ann, arcname="annotation.pbtxt", recursive=False)
            _add_tree(tar, os.path.join(root, "brain", sid), "brain/")
    return out.getvalue()


def unpack_agy(blob, root, sid):
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
        members = {m.name: m for m in tar.getmembers() if m.isfile()}
        meta = json.loads(tar.extractfile(members["meta.json"]).read())
        if meta.get("session_id") != sid or "agy.db" not in members:
            raise ValueError("not an archive of Antigravity conversation %s" % sid)
        for name, m in members.items():
            if name.startswith("brain/"):
                rel = _safe_rel(name, "brain/")
                if rel:
                    path = os.path.join(root, "brain", sid, rel)
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with open(path, "wb") as f:
                        f.write(tar.extractfile(m).read())
        if "annotation.pbtxt" in members:
            os.makedirs(os.path.join(root, "annotations"), exist_ok=True)
            with open(os.path.join(root, "annotations", sid + ".pbtxt"), "wb") as f:
                f.write(tar.extractfile(members["annotation.pbtxt"]).read())
        db = os.path.join(root, "conversations", sid + ".db")
        os.makedirs(os.path.dirname(db), exist_ok=True)
        with open(db + ".moving", "wb") as f:
            f.write(tar.extractfile(members["agy.db"]).read())
        for stale in (db + "-wal", db + "-shm"):
            if os.path.exists(stale):
                os.remove(stale)
        os.replace(db + ".moving", db)
    return meta
