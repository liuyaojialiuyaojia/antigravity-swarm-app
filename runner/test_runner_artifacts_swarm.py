import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

import runner
from test_runner import (
    _SwarmdHTTPTestBase,
    _make_jpeg_bytes,
    _make_planner_step,
    _make_png,
    _make_tool_step,
    _make_user_step,
    _write_db,
)


def _free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _hdr(headers, name, default=None):
    target = name.lower()
    for k, v in headers.items():
        if k.lower() == target:
            return v
    return default


class SwarmdBrainAndArtifactsTest(_SwarmdHTTPTestBase):
    def test_controlled_brain_static_security_etag_and_no_gzip(self):
        sid = "conv-brain-sec"
        self._create_cli_session(sid, [(0, 14, 3, _make_user_step(text="hello"))])
        brain = os.path.join(self.cli_dir, "brain", sid)
        os.makedirs(os.path.join(brain, ".system_generated", "swarm"), exist_ok=True)
        os.makedirs(os.path.join(brain, ".user_uploaded"), exist_ok=True)
        os.makedirs(os.path.join(brain, "sub"), exist_ok=True)

        md_path = os.path.join(brain, "report.md")
        with open(md_path, "w", encoding="utf-8") as f:
            f.write("# Report\nHello world\n")
        png_path = os.path.join(brain, "sub", "chart.png")
        with open(png_path, "wb") as f:
            f.write(_make_png((10, 120, 220)))
        with open(os.path.join(brain, "secret.py"), "w", encoding="utf-8") as f:
            f.write("print('nope')\n")
        with open(os.path.join(brain, ".system_generated", "swarm", "members.json"), "w") as f:
            json.dump({"title": "x", "members": {}}, f)
        with open(os.path.join(brain, ".user_uploaded", "up.png"), "wb") as f:
            f.write(_make_png())

        outside = os.path.join(self.root, "outside.md")
        with open(outside, "w", encoding="utf-8") as f:
            f.write("secret outside")
        symlink_escape = os.path.join(brain, "escape.md")
        os.symlink(outside, symlink_escape)

        big_path = os.path.join(brain, "huge.md")
        with open(big_path, "wb") as f:
            f.write(b"a" * (runner.BRAIN_MAX_BYTES + 1))

        # 1) Valid markdown read with Accept-Encoding: gzip -> 200, ETag, Cache-Control, NO Content-Encoding
        code, headers, body = self.request(
            "GET", f"/v1/sessions/{sid}/brain/report.md",
            headers={"Accept-Encoding": "gzip, deflate, br"},
        )
        self.assertEqual(code, 200)
        self.assertEqual(body.decode("utf-8"), "# Report\nHello world\n")
        self.assertIn("text/markdown", _hdr(headers, "Content-Type", ""))
        self.assertEqual(_hdr(headers, "Cache-Control"), "private, max-age=3600")
        self.assertIsNone(_hdr(headers, "Content-Encoding"))
        etag = _hdr(headers, "ETag")
        self.assertTrue(etag)

        # 2) ETag 304 Not Modified
        code304, headers304, body304 = self.request(
            "GET", f"/v1/sessions/{sid}/brain/report.md",
            headers={"If-None-Match": etag},
        )
        self.assertEqual(code304, 304)
        self.assertEqual(body304, b"")
        self.assertEqual(_hdr(headers304, "ETag"), etag)

        # 3) Valid nested PNG + thumb=1
        code_img, h_img, b_img = self.request("GET", f"/v1/sessions/{sid}/brain/sub/chart.png?thumb=1")
        self.assertEqual(code_img, 200)
        self.assertEqual(_hdr(h_img, "Content-Type"), "image/png")
        self.assertTrue(b_img.startswith(b"\x89PNG\r\n\x1a\n"))

        # 4) Path traversal, symlink escape, .system_generated, .user_uploaded, bad ext -> 403
        for bad_path in (
            f"/v1/sessions/{sid}/brain/../outside.md",
            f"/v1/sessions/{sid}/brain/%2e%2e/outside.md",
            f"/v1/sessions/{sid}/brain/sub%2F..%2F..%2Foutside.md",
            f"/v1/sessions/{sid}/brain/escape.md",
            f"/v1/sessions/{sid}/brain/.system_generated/swarm/members.json",
            f"/v1/sessions/{sid}/brain/.user_uploaded/up.png",
            f"/v1/sessions/{sid}/brain/secret.py",
        ):
            bad_code, _, _ = self.request("GET", bad_path)
            self.assertEqual(bad_code, 403, f"expected 403 for {bad_path}, got {bad_code}")

        # 5) Over 8 MB -> 413; missing -> 404
        self.assertEqual(self.request("GET", f"/v1/sessions/{sid}/brain/huge.md")[0], 413)
        self.assertEqual(self.request("GET", f"/v1/sessions/{sid}/brain/missing.md")[0], 404)

    def test_artifacts_folder_by_board_id_merges_with_brain(self):
        sid = "conv-own-art"
        self._create_cli_session(sid, [(0, 14, 3, _make_user_step(text="hello"))])
        brain = os.path.join(self.cli_dir, "brain", sid)
        os.makedirs(brain, exist_ok=True)
        with open(os.path.join(brain, "plan.md"), "w", encoding="utf-8") as f:
            f.write("# brain plan")
        with open(os.path.join(brain, "both.md"), "w", encoding="utf-8") as f:
            f.write("brain copy")
        runner.STORE.board_names["file-home"] = sid
        own = os.path.join(self.artifacts_dir, "file-home")
        os.makedirs(os.path.join(own, "shots"), exist_ok=True)
        os.makedirs(os.path.join(own, ".cache"), exist_ok=True)
        with open(os.path.join(own, "both.md"), "w", encoding="utf-8") as f:
            f.write("own copy")
        with open(os.path.join(own, "shots", "a.png"), "wb") as f:
            f.write(_make_png())
        with open(os.path.join(own, ".cache", "b.png"), "wb") as f:
            f.write(_make_png())
        with open(os.path.join(own, "notes.py"), "w", encoding="utf-8") as f:
            f.write("x = 1")

        code, _, body = self.request("GET", f"/v1/sessions/{sid}/artifacts")
        self.assertEqual(code, 200)
        rels = sorted(a["relPath"] for a in json.loads(body)["artifacts"])
        self.assertEqual(rels, ["both.md", "plan.md", "shots/a.png"])
        code, _, body = self.request("GET", f"/v1/sessions/{sid}/brain/both.md")
        self.assertEqual((code, body), (200, b"own copy"))
        code, _, _ = self.request("GET", f"/v1/sessions/{sid}/brain/shots/a.png")
        self.assertEqual(code, 200)
        code, _, _ = self.request("GET", f"/v1/sessions/{sid}/brain/.cache/b.png")
        self.assertEqual(code, 403)

        # A conversation with no board id and no brain folder: its folder is named for the conversation.
        other = "conv-no-name"
        os.makedirs(os.path.join(self.artifacts_dir, other))
        with open(os.path.join(self.artifacts_dir, other, "r.html"), "w", encoding="utf-8") as f:
            f.write("<p>hi</p>")
        code, _, body = self.request("GET", f"/v1/sessions/{other}/artifacts")
        self.assertEqual([a["relPath"] for a in json.loads(body)["artifacts"]], ["r.html"])

    def test_artifacts_dir_priority_16mb_limit_sync_trigger_and_legacy_durable_path_fallback(self):
        self.assertEqual(runner.BRAIN_MAX_BYTES, 16 * 1024 * 1024)
        sid = "conv-art-dir-1"
        self._create_cli_session(sid, [(0, 14, 3, _make_user_step(text="hello"))])
        runner.STORE.board_names["ws-art"] = sid

        # 1) artifacts_dir_for always resolves to ~/artifacts/<key>
        art_dir = os.path.join(self.artifacts_dir, "ws-art")
        self.assertEqual(runner.STORE.artifacts_dir_for(sid), art_dir)
        os.makedirs(art_dir, exist_ok=True)
        with open(os.path.join(art_dir, "new.md"), "w", encoding="utf-8") as f:
            f.write("# Artifact\n")
        with open(os.path.join(art_dir, "data.csv"), "w", encoding="utf-8") as f:
            f.write("a,b\n1,2\n")
        with open(os.path.join(art_dir, "notes.txt"), "w", encoding="utf-8") as f:
            f.write("plain text\n")
        self.assertEqual(runner.STORE.artifacts_dir_for(sid), art_dir)
        code, _, body = self.request("GET", f"/v1/sessions/{sid}/artifacts")
        self.assertEqual(code, 200)
        self.assertEqual(sorted(a["relPath"] for a in json.loads(body)["artifacts"]), ["data.csv", "new.md", "notes.txt"])
        code_txt, _, raw_txt = self.request("GET", f"/v1/sessions/{sid}/artifacts/notes.txt")
        self.assertEqual(code_txt, 200)
        self.assertEqual(json.loads(raw_txt)["content"], "plain text\n")

        # 2) emit_artifacts(quiet=False) triggers r2state.sync_artifacts with the board key
        synced = []
        orig_sync = runner.r2state.sync_artifacts
        runner.r2state.sync_artifacts = lambda scope=None: synced.append(scope)
        try:
            runner.STORE.emit_artifacts(quiet=False)
            self.assertEqual(synced, ["ws-art"])
        finally:
            runner.r2state.sync_artifacts = orig_sync

        # 3) Missing artifacts dir still resolves to ~/artifacts/<key>
        sid2 = "conv-art-dir-2"
        self._create_cli_session(sid2, [(0, 14, 3, _make_user_step(text="hi"))])
        runner.STORE.board_names["sym-agent"] = sid2
        self.assertEqual(runner.STORE.artifacts_dir_for(sid2), os.path.join(self.artifacts_dir, "sym-agent"))

        # 4) Legacy ~/durable/... path maps transparently to ~/artifacts/... when missing on disk
        self.assertEqual(
            runner._legacy_durable_to_artifacts("/home/alice/durable/demo/index.html"),
            "/home/alice/artifacts/demo/index.html",
        )
        self.assertEqual(
            runner._legacy_durable_to_artifacts("/Users/alice/durable/demo/index.html"),
            "/Users/alice/artifacts/demo/index.html",
        )
        self.assertEqual(
            runner._legacy_durable_to_artifacts("/home/alice/durable"),
            "/home/alice/artifacts",
        )
        self.assertIsNone(runner._legacy_durable_to_artifacts("/home/alice/workspace/durable/a.md"))

    def test_artifact_scan_slim_tool_keys_detail_feedback_and_mtime_reset(self):
        sid = "conv-art-1"
        brain = os.path.join(self.cli_dir, "brain", sid)
        os.makedirs(os.path.join(brain, "scratch"), exist_ok=True)
        plan_path = os.path.join(brain, "implementation_plan.md")
        widget_path = os.path.join(brain, "widget.html")
        shot_path = os.path.join(brain, "preview.png")

        with open(plan_path, "w", encoding="utf-8") as f:
            f.write("# Plan\nStep 1\n")
        with open(plan_path + ".metadata.json", "w", encoding="utf-8") as f:
            json.dump({
                "summary": "Implementation roadmap",
                "updatedAt": "2026-11-24T10:00:00Z",
                "userFacing": True,
            }, f)
        with open(widget_path, "w", encoding="utf-8") as f:
            f.write("<div>Chart</div>")
        with open(shot_path, "wb") as f:
            f.write(_make_png((20, 200, 100)))
        with open(os.path.join(brain, "scratch", "tmp.md"), "w", encoding="utf-8") as f:
            f.write("ignore scratch")
        with open(os.path.join(brain, "ignored.py"), "w", encoding="utf-8") as f:
            f.write("x = 1")

        steps = [
            (0, 14, 3, _make_user_step(text="Write plan")),
            (1, 132, 3, _make_tool_step(
                name="write_file",
                args={
                    "Path": plan_path,
                    "ArtifactMetadata": {
                        "UserFacing": True,
                        "RequestFeedback": True,
                        "Summary": "Implementation roadmap",
                    },
                },
                verb="Wrote",
                icon="edit",
                summary="implementation_plan.md",
                output="Created file.",
            )),
            (2, 132, 3, _make_tool_step(
                name="write_file",
                args={
                    "Path": widget_path,
                    "ArtifactMetadata": json.dumps({
                        "UserFacing": True,
                        "RequestFeedback": False,
                        "Summary": "Interactive widget",
                    }),
                },
                verb="Wrote",
                icon="edit",
                summary="widget.html",
                output="Created file.",
            )),
        ]
        s = self._create_cli_session(sid, steps)
        runner.STORE.scan()

        # 1) Slim session detail carries tool.artifact (via SLIM_TOOL_KEYS) AND session.artifacts
        code, _, raw = self.request("GET", f"/v1/sessions/{sid}?slim=1")
        self.assertEqual(code, 200)
        doc = json.loads(raw)
        tool_items = [it for it in doc["session"]["items"] if it["kind"] == "tool"]
        self.assertEqual(len(tool_items), 2)
        self.assertEqual(tool_items[0]["tool"]["artifact"]["relPath"], "implementation_plan.md")
        self.assertTrue(tool_items[0]["tool"]["artifact"]["requestFeedback"])
        self.assertEqual(tool_items[0]["tool"]["artifact"]["kind"], "markdown")
        self.assertEqual(tool_items[1]["tool"]["artifact"]["relPath"], "widget.html")
        self.assertEqual(tool_items[1]["tool"]["artifact"]["kind"], "html")
        self.assertFalse(tool_items[1]["tool"]["artifact"]["requestFeedback"])

        # 2) GET /v1/sessions/<id>/artifacts
        code, _, raw_arts = self.request("GET", f"/v1/sessions/{sid}/artifacts")
        self.assertEqual(code, 200)
        arts = {a["relPath"]: a for a in json.loads(raw_arts)["artifacts"]}
        self.assertEqual(set(arts.keys()), {"implementation_plan.md", "widget.html", "preview.png"})
        self.assertTrue(arts["implementation_plan.md"]["requestFeedback"])
        self.assertFalse(arts["implementation_plan.md"]["approved"])
        self.assertEqual(arts["implementation_plan.md"]["summary"], "Implementation roadmap")
        self.assertEqual(arts["implementation_plan.md"]["url"], f"/v1/sessions/{sid}/brain/implementation_plan.md")
        self.assertEqual(arts["preview.png"]["kind"], "image")

        # 3) GET /v1/sessions/<id>/artifacts/<rel>
        code, _, raw_det = self.request("GET", f"/v1/sessions/{sid}/artifacts/implementation_plan.md")
        self.assertEqual(code, 200)
        det = json.loads(raw_det)
        self.assertEqual(det["content"], "# Plan\nStep 1\n")
        self.assertEqual(det["artifact"]["relPath"], "implementation_plan.md")

        code_img, _, raw_img_det = self.request("GET", f"/v1/sessions/{sid}/artifacts/preview.png")
        self.assertEqual(code_img, 200)
        self.assertIsNone(json.loads(raw_img_det)["content"])

        # 4) POST feedback: comment requires non-empty text
        self.assertEqual(
            self.request("POST", f"/v1/sessions/{sid}/artifacts/implementation_plan.md/feedback",
                         body={"action": "comment", "text": "   "})[0],
            400,
        )

        # 5) POST feedback: comment sends message and does NOT approve
        sent_prompts = []
        orig_send = runner.STORE.send
        def fake_send(sess, text, attachments=None, invert=False, shown=None):
            sent_prompts.append((sess.id, text))
            return {"id": "live-fake", "kind": "user", "text": text}
        runner.STORE.send = fake_send
        try:
            code_c, _, raw_c = self.request(
                "POST", f"/v1/sessions/{sid}/artifacts/implementation_plan.md/feedback",
                body={"action": "comment", "text": "Please add rollback section"},
            )
            self.assertEqual(code_c, 200)
            res_c = json.loads(raw_c)
            self.assertEqual(res_c["mode"], "message")
            self.assertFalse(res_c["artifact"]["approved"])
            self.assertIn("Please add rollback section", sent_prompts[-1][1])

            # 6) POST feedback: proceed via message sets approved=True & emits SSE v2 artifacts event
            seq0 = runner.EVENTS.seq
            code_p, _, raw_p = self.request(
                "POST", f"/v1/sessions/{sid}/artifacts/implementation_plan.md/feedback",
                body={"action": "proceed"},
            )
            self.assertEqual(code_p, 200)
            res_p = json.loads(raw_p)
            self.assertEqual(res_p["mode"], "message")
            self.assertTrue(res_p["artifact"]["approved"])
            self.assertIsNotNone(res_p["artifact"]["approvedAt"])
            self.assertEqual(sent_prompts[-1][1], "Proceed")
            evs = runner.EVENTS.since(seq0, 0.05)
            self.assertTrue(any(e["type"] == "artifacts" and e["session"] == sid for e in evs))

            # 7) File mtime update automatically clears approved
            st_old = os.stat(plan_path)
            with open(plan_path, "w", encoding="utf-8") as f:
                f.write("# Plan v2\nUpdated\n")
            os.utime(plan_path, (st_old.st_mtime + 10.0, st_old.st_mtime + 10.0))
            code_after, _, raw_after = self.request("GET", f"/v1/sessions/{sid}/artifacts")
            self.assertEqual(code_after, 200)
            plan_after = next(a for a in json.loads(raw_after)["artifacts"] if a["relPath"] == "implementation_plan.md")
            self.assertFalse(plan_after["approved"])
            self.assertIsNone(plan_after["approvedAt"])

            # 8) Pending ACP request path: resolves ACP request directly instead of calling STORE.send
            acp_answer = {}
            def wait_q():
                acp_answer["res"] = runner.STORE.ask(sid, {
                    "title": "Approve plan?",
                    "options": [{"id": "allow_once", "name": "Proceed"}, {"id": "deny", "name": "Cancel"}],
                })
            t = threading.Thread(target=wait_q, daemon=True)
            t.start()
            deadline = time.time() + 2.0
            while s.question is None and time.time() < deadline:
                time.sleep(0.01)
            self.assertIsNotNone(s.question)
            before_count = len(sent_prompts)
            code_acp, _, raw_acp = self.request(
                "POST", f"/v1/sessions/{sid}/artifacts/implementation_plan.md/feedback",
                body={"action": "proceed"},
            )
            t.join(timeout=2.0)
            self.assertEqual(code_acp, 200)
            res_acp = json.loads(raw_acp)
            self.assertEqual(res_acp["mode"], "acp")
            self.assertTrue(res_acp["artifact"]["approved"])
            self.assertEqual(acp_answer.get("res"), {"option": "allow_once"})
            self.assertEqual(len(sent_prompts), before_count)
        finally:
            runner.STORE.send = orig_send


class SwarmProtocolExtensionsTest(_SwarmdHTTPTestBase):
    def test_plan_view_fallback_channels_frames_and_attention(self):
        coord = "coord-adv-1"
        worker_a = "worker-ui-1"
        worker_b = "worker-api-1"
        mon = "worker-mon-1"

        s_coord = self._create_cli_session(coord, [
            (0, 14, 3, _make_user_step(text="Build UI")),
            (1, 15, 3, _make_planner_step(answer="Dispatched workers")),
        ])
        s_wa = self._create_cli_session(worker_a, [
            (0, 14, 3, _make_user_step(text="UI work")),
            (1, 15, 3, _make_planner_step(answer="Done with screenshots")),
        ])
        # worker_b ends with a quota error step (kind=17)
        from test_runner import _pb_bytes, _pb_varint
        quota_err = _pb_varint(1, 17) + _pb_varint(4, 7) + _pb_bytes(5, _pb_bytes(1, _pb_varint(1, 1795220200))) + _pb_bytes(
            24, _pb_bytes(3, _pb_bytes(2, "RESOURCE_EXHAUSTED: 429 quota exceeded"))
        )
        s_wb = self._create_cli_session(worker_b, [(0, 14, 3, _make_user_step(text="API work")), (1, 17, 7, quota_err)])
        s_mon = self._create_cli_session(mon, [
            (0, 14, 3, _make_user_step(text="Monitor")),
            (1, 15, 3, _make_planner_step(answer="Watching")),
        ])
        for sess in (s_coord, s_wa, s_wb, s_mon):
            sess.read_db()

        swarm_dir = os.path.join(self.cli_dir, "brain", coord, ".system_generated", "swarm")
        os.makedirs(swarm_dir, exist_ok=True)
        worker_brain = os.path.join(self.cli_dir, "brain", worker_a)
        os.makedirs(worker_brain, exist_ok=True)

        # Create 26 screenshots in worker_a's brain to verify 24-frame cap + dedup
        shot_paths = []
        for i in range(26):
            p = os.path.join(worker_brain, f"shot_{i:02d}.png")
            with open(p, "wb") as f:
                f.write(_make_png((i * 8 % 255, 80, 160)))
            shot_paths.append(p)
        outside_img = os.path.join(self.root, "outside.png")
        with open(outside_img, "wb") as f:
            f.write(_make_png())

        # Also put a registered frame inside coord's .system_generated/swarm/ to verify exception rule
        swarm_frame = os.path.join(swarm_dir, "snap.png")
        with open(swarm_frame, "wb") as f:
            f.write(_make_png((200, 50, 50)))
        with open(os.path.join(swarm_dir, "secret.json"), "w") as f:
            f.write("{}")

        group_members = [
            {"name": "ui-eng", "session": worker_a, "role": "worker"},
            {"name": "api-eng", "session": worker_b, "role": "worker"},
            {"name": "monitor", "session": mon, "role": "monitor"},
        ]

        board_lines = [
            # Coordinator quotes Screenshot format -> MUST be excluded from frames!
            {"seq": 1, "agent": "coordinator", "text": f"Brief: Screenshot: {shot_paths[0]} | example", "time": "2026-11-24 10:00:00"},
            {"seq": 2, "agent": "coordinator", "text": "Created #design", "channel": "design",
             "control": {"op": "create", "channel": "design", "topic": "Visual reviews"}, "time": "2026-11-24 10:01:00"},
            {"seq": 3, "agent": "ui-eng", "channel": "design",
             "text": f"Outside shot ignored\nScreenshot: {outside_img} | outside\nScreenshot: {shot_paths[0]} | first pass",
             "time": "2026-11-24 10:02:00"},
        ]
        seq = 4
        for i in range(1, 26):
            board_lines.append({
                "seq": seq, "agent": "ui-eng",
                "text": f"Iteration {i}\nScreenshot: {shot_paths[i]} | step {i}",
                "time": f"2026-11-24 10:{i:02d}:00",
            })
            seq += 1
        # Add swarm_dir frame from worker + monitor stall + monitor screenshot (ignored)
        board_lines.append({
            "seq": seq, "agent": "ui-eng",
            "text": f"Screenshot: {swarm_frame} | swarm frame",
            "time": "2026-11-24 10:30:00",
        })
        seq += 1
        board_lines.append({
            "seq": seq, "agent": "monitor",
            "text": f"[stall] @coordinator everyone idle for 5m\nScreenshot: {shot_paths[0]} | monitor ignored",
            "time": "2026-11-24 10:35:00",
        })

        # 1) Channels, frames, attention
        self.assertEqual(
            self.request("POST", "/v1/board", body={"session": coord, "title": "UI Overhaul", "members": group_members, "posts": board_lines})[0],
            200,
        )
        code, _, raw = self.request("GET", f"/v1/swarms/{coord}")
        self.assertEqual(code, 200)
        sw = json.loads(raw)["swarm"]
        self.assertNotIn("plan", sw)
        self.assertEqual([c["name"] for c in sw["channels"]], ["main", "design"])
        self.assertEqual(sw["channels"][1]["topic"], "Visual reviews")
        self.assertEqual(sw["board"][0]["channel"], "main")
        self.assertEqual(sw["board"][1]["control"]["op"], "create")

        # Frames: capped at 24, outside image excluded, coordinator/monitor excluded, swarm_frame included
        self.assertEqual(len(sw["frames"]), 24)
        self.assertEqual(sw["frames"][-1]["caption"], "swarm frame")
        self.assertEqual(sw["frames"][-1]["agent"], "ui-eng")
        fid = sw["frames"][-1]["id"]
        self.assertEqual(sw["frames"][-1]["url"], f"/v1/swarms/{coord}/frames/{fid}")

        # Frame endpoint serves valid PNG with ETag & no gzip; unlisted frame -> 404
        fc, fh, fb = self.request("GET", sw["frames"][-1]["url"], headers={"Accept-Encoding": "gzip"})
        self.assertEqual(fc, 200)
        self.assertEqual(_hdr(fh, "Content-Type"), "image/png")
        self.assertIsNone(_hdr(fh, "Content-Encoding"))
        self.assertTrue(_hdr(fh, "ETag"))
        self.assertTrue(fb.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(self.request("GET", f"/v1/swarms/{coord}/frames/f-doesnotexist")[0], 404)

        # Registered swarm frame under .system_generated/swarm/ is also accessible via /brain/
        sc, _, sb = self.request("GET", f"/v1/sessions/{coord}/brain/.system_generated/swarm/snap.png")
        self.assertEqual(sc, 200)
        self.assertTrue(sb.startswith(b"\x89PNG\r\n\x1a\n"))
        # Unregistered file in .system_generated/swarm/ is still 403
        self.assertEqual(self.request("GET", f"/v1/sessions/{coord}/brain/.system_generated/swarm/secret.json")[0], 403)

        # Attention includes both monitor [stall] and api-eng quota alert
        att_kinds = {(a["kind"], a["agent"]) for a in sw["attention"]}
        self.assertIn(("stall", "monitor"), att_kinds)
        self.assertIn(("quota", "api-eng"), att_kinds)

        # 2) Newer team post supersedes @monitor [stall], and archive control marks channel archived
        with runner.STORE.lock:
            runner.STORE.emit_swarms(quiet=True)
        seq_meta = runner.EVENTS.seq
        board_lines.extend([
            {
                "seq": seq + 1, "agent": "coordinator", "channel": "design",
                "text": "Archived #design", "control": {"op": "archive", "channel": "design"},
            },
            {
                "seq": seq + 2, "agent": "coordinator", "text": "[done] Shipped everything",
            },
        ])
        self.assertEqual(
            self.request("POST", "/v1/board", body={"session": coord, "title": "UI Overhaul", "members": group_members, "posts": board_lines})[0],
            200,
        )
        with runner.STORE.lock:
            runner.STORE.emit_swarms(quiet=False)
        evs = runner.EVENTS.since(seq_meta, 0.05)
        self.assertTrue(any(e["type"] == "swarm_meta" for e in evs))
        sw_done = json.loads(self.request("GET", f"/v1/swarms/{coord}")[2])["swarm"]
        ch_design = next(c for c in sw_done["channels"] if c["name"] == "design")
        self.assertTrue(ch_design["archived"])
        self.assertFalse(any(a["kind"] == "stall" for a in sw_done["attention"]))


class SwarmdSubprocessE2ETest(unittest.TestCase):
    def test_isolated_runner_http_and_sse_v2_e2e(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        fake_home = tmp.name
        cli_dir = os.path.join(fake_home, ".gemini", "antigravity-cli")
        os.makedirs(os.path.join(cli_dir, "conversations"), exist_ok=True)
        coord = "coord-e2e-1"
        worker = "worker-e2e-1"
        _write_db(os.path.join(cli_dir, "conversations", f"{coord}.db"), [(0, 14, 3, _make_user_step(text="Run e2e"))])
        _write_db(os.path.join(cli_dir, "conversations", f"{worker}.db"), [(0, 14, 3, _make_user_step(text="Worker e2e"))])

        os.makedirs(os.path.join(cli_dir, "brain", coord), exist_ok=True)
        base_group = {
            "session": coord,
            "title": "E2E Swarm",
            "members": [{"name": "ui-eng", "session": worker}],
            "posts": [{"seq": 1, "agent": "coordinator", "text": "Start"}],
        }
        state_dir = os.path.join(fake_home, ".local", "share", "agentix")
        os.makedirs(state_dir, exist_ok=True)
        with open(os.path.join(state_dir, "groups.json"), "w", encoding="utf-8") as f:
            json.dump({coord: base_group}, f)

        port = _free_port()
        env = dict(os.environ, HOME=fake_home, RUNNER_PORT=str(port), RUNNER_NO_AGY="1")
        server_script = os.path.join(os.path.dirname(os.path.abspath(runner.__file__)), "runner.py")
        proc = subprocess.Popen(
            [sys.executable, server_script],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        def _cleanup_proc():
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
            if proc.stdout:
                proc.stdout.close()
        self.addCleanup(_cleanup_proc)

        def post_board(payload):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            raw = json.dumps(payload).encode("utf-8")
            c.request("POST", "/v1/board", body=raw, headers={"Content-Type": "application/json", "Content-Length": str(len(raw))})
            r = c.getresponse()
            r.read()
            c.close()
            self.assertEqual(r.status, 200)

        # Wait for /v1/health
        boot = None
        seq = 0
        deadline = time.time() + 10.0
        while time.time() < deadline:
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                conn.request("GET", "/v1/health")
                resp = conn.getresponse()
                data = json.loads(resp.read())
                conn.close()
                if resp.status == 200 and data.get("boot"):
                    boot = data["boot"]
                    seq = data["seq"]
                    break
            except OSError:
                time.sleep(0.1)
        self.assertIsNotNone(boot, "isolated runner failed to start")

        # Open SSE stream in background thread
        received = []
        sse_ready = threading.Event()
        stop_sse = threading.Event()

        def read_sse():
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            c.request("GET", f"/v1/events?since={seq}&boot={boot}")
            r = c.getresponse()
            sse_ready.set()
            try:
                while not stop_sse.is_set():
                    line = r.fp.readline()
                    if not line:
                        break
                    s = line.decode("utf-8", "replace").strip()
                    if s.startswith("data: "):
                        received.append(json.loads(s[6:]))
            except OSError:
                pass
            finally:
                c.close()

        t = threading.Thread(target=read_sse, daemon=True)
        t.start()
        self.assertTrue(sse_ready.wait(3.0))

        # Now write screenshot in worker brain, push updated board, and write artifact in coord brain
        worker_brain = os.path.join(cli_dir, "brain", worker)
        os.makedirs(worker_brain, exist_ok=True)
        shot = os.path.join(worker_brain, "frame1.jpg")
        with open(shot, "wb") as f:
            f.write(_make_jpeg_bytes())
        post_board(dict(base_group, posts=base_group["posts"] + [
            {"seq": 2, "agent": "ui-eng", "text": f"Done\nScreenshot: {shot} | Live frame"},
        ]))
        coord_art = os.path.join(cli_dir, "brain", coord, "summary.md")
        with open(coord_art, "w", encoding="utf-8") as f:
            f.write("# Summary\nAll good.\n")

        # Wait up to 6s for pump() scan cycle (2.5s) to emit both swarm_meta and artifacts over SSE v2
        deadline = time.time() + 6.5
        while time.time() < deadline:
            types = {e.get("type") for e in received}
            if "swarm_meta" in types and "artifacts" in types:
                break
            time.sleep(0.15)
        stop_sse.set()

        types = {e.get("type") for e in received}
        self.assertIn("swarm_meta", types, f"missing swarm_meta in {received}")
        self.assertIn("artifacts", types, f"missing artifacts in {received}")

        meta_ev = next(e for e in received if e.get("type") == "swarm_meta" and e.get("frames"))
        self.assertEqual(len(meta_ev["frames"]), 1)

        # Fetch the frame over HTTP and verify JPEG + ETag + no gzip
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        c.request("GET", meta_ev["frames"][0]["url"], headers={"Accept-Encoding": "gzip"})
        r = c.getresponse()
        body = r.read()
        self.assertEqual(r.status, 200)
        self.assertEqual(r.getheader("Content-Type"), "image/jpeg")
        self.assertIsNone(r.getheader("Content-Encoding"))
        self.assertTrue(r.getheader("ETag"))
        self.assertTrue(body.startswith(b"\xff\xd8\xff"))
        c.close()

        # Fetch artifact over /brain/ and /artifacts/
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        c.request("GET", f"/v1/sessions/{coord}/artifacts/summary.md")
        r = c.getresponse()
        det = json.loads(r.read())
        self.assertEqual(r.status, 200)
        self.assertEqual(det["content"], "# Summary\nAll good.\n")
        c.close()


if __name__ == "__main__":
    unittest.main()
