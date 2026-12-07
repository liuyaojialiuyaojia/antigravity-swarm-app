"""Unit tests for live_summary.py: presence gating, first-tool kick-in, halving catch-up,
<=20 CJK-width clamping, deduplication, and dynamic compression."""

import os
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import live_summary as ls


def _tool(idx, name="read_file", act="Read", detail="a.py", status="done", output=""):
    return {
        "id": f"t{idx}",
        "ord": idx + 1,
        "kind": "tool",
        "ts": 1700000000 + idx,
        "tool": {"name": name, "act": [act, act], "detail": detail, "status": status, "output": output},
    }


def _thought(idx, text="Checking details"):
    return {"id": f"th{idx}", "ord": idx + 1, "kind": "thought", "ts": 1700000000 + idx, "text": text}


class LiveSummaryHelpersTest(unittest.TestCase):
    def test_halving_catchup_converges_fast(self):
        # 100 events -> 52 (rem 48) -> 24 -> 12 -> 6 -> 3 -> 3 (<= 6 batches!)
        rem = 100
        batches = []
        while rem > 0:
            b = ls.next_batch_size(rem)
            self.assertGreater(b, 0)
            batches.append(b)
            rem -= b
        self.assertLessEqual(len(batches), 6, f"batches={batches}")
        # Verify monotonic decrease (coarse early, fine recent)
        self.assertGreater(batches[0], batches[-1])
        # Huge backlog (500 events) still converges in <= 6 batches
        rem = 500
        batches_big = []
        while rem > 0:
            b = ls.next_batch_size(rem)
            batches_big.append(b)
            rem -= b
        self.assertLessEqual(len(batches_big), 6, f"batches_big={batches_big}")

    def test_clamp_summary_enforces_single_line_budget(self):
        self.assertEqual(ls.clamp_summary("「翻看更早的群聊记录。」"), "翻看更早的群聊记录")
        self.assertEqual(ls.clamp_summary("SKIP"), "SKIP")
        # Realistic <= 20.5 CJK-width summaries (full iPhone 390pt width) pass untouched without ellipsis
        fit = "已核实 440469 因过滤过严丢掉四成样本"
        self.assertLessEqual(ls.cjk_width(fit), ls.SINGLE_LINE_MAX_WIDTH)
        self.assertEqual(ls.clamp_summary(fit), fit)
        # Comma-joined overshoots extract the complete leading clause (>= 8.0 width)
        two_clause = "阿里活动下午四点前开放入场，落地打车赶过去时间完全来得及"
        self.assertEqual(ls.clamp_summary(two_clause), "阿里活动下午四点前开放入场")
        self.assertLessEqual(ls.cjk_width(ls.clamp_summary(two_clause)), ls.SINGLE_LINE_MAX_WIDTH)
        # Enumeration overshoot falls back to leading item before `、`
        enum_over = "想通了基线不引入偏差、critic 失效等于奖励反向"
        self.assertEqual(ls.clamp_summary(enum_over), "想通了基线不引入偏差")
        # Unbreakable long string hits hard single-line safety cap
        runaway = "一二三四五六七八九十" * 3
        clamped = ls.clamp_summary(runaway)
        self.assertLessEqual(ls.cjk_width(clamped), ls.SINGLE_LINE_MAX_WIDTH)
        self.assertTrue(clamped.endswith("…"))

    def test_call_llm_compresses_overlong_single_clause_without_ellipsis(self):
        import io
        import json

        class _Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        # 1. Full-width 18-char output -> 1 call, returned untouched
        seen = []
        def open_short(req, timeout=5):
            seen.append(json.loads(req.data.decode("utf-8")))
            return _Resp(json.dumps({"choices": [{"message": {"content": "已核实 440469 因过滤过严丢掉四成样本"}}]}).encode())

        res1 = ls.call_llm("ctx", config={"base_url": "http://x", "api_key": "k"}, models=("openrouter/deepseek/deepseek-v4.1-flash",), opener=open_short)
        self.assertEqual(res1, "已核实 440469 因过滤过严丢掉四成样本")
        self.assertEqual(len(seen), 1)

        # 2. Comma-joined overshoot -> 1 call, clean leading clause extracted
        seen.clear()
        def open_comma(req, timeout=5):
            seen.append(json.loads(req.data.decode("utf-8")))
            return _Resp(json.dumps({"choices": [{"message": {"content": "已加载 learn skill 偏好，摸清第一性原理和高密度表达要求"}}]}).encode())

        res2 = ls.call_llm("ctx", config={"base_url": "http://x", "api_key": "k"}, models=("openrouter/deepseek/deepseek-v4.1-flash",), opener=open_comma)
        self.assertEqual(res2, "已加载 learn skill 偏好")
        self.assertEqual(len(seen), 1)

        # 3. Unsplit overlong single clause -> triggers lightweight compression pass (2nd call), zero ellipsis!
        seen.clear()
        replies = iter([
            "已核实 440469 确实踩中 selectType=7 过滤过严导致四成训练样本丢失",
            "440469 踩中过滤过严丢掉四成样本",
        ])
        def open_compress(req, timeout=5):
            seen.append(json.loads(req.data.decode("utf-8")))
            return _Resp(json.dumps({"choices": [{"message": {"content": next(replies)}}]}).encode())

        res3 = ls.call_llm("ctx", config={"base_url": "http://x", "api_key": "k"}, models=("openrouter/deepseek/deepseek-v4.1-flash",), opener=open_compress)
        self.assertEqual(res3, "440469 踩中过滤过严丢掉四成样本")
        self.assertNotIn("…", res3)
        self.assertEqual(len(seen), 2)
        self.assertIn("压缩", seen[1]["messages"][0]["content"])

    def test_near_duplicate(self):
        self.assertTrue(ls.is_near_duplicate("翻看更早的群聊记录", "翻看更早的群聊记录"))
        self.assertTrue(ls.is_near_duplicate("微信窗口被挡住，点不到搜索框", "微信窗口还是被挡住，点不到搜索框"))
        self.assertFalse(ls.is_near_duplicate("翻看群聊记录", "发现转发图片取不到"))

    def test_thought_only_paragraphs_count_as_steps_and_skip_boilerplate(self):
        # Boilerplate-only tools with no real thoughts do not trigger
        items = [
            {"id": "u1", "ord": 1, "kind": "user", "text": "帮我看看"},
            _tool(2, name="ToolSearch", act="Search tools"),
            _tool(3, name="Skill", act="Load skill"),
        ]
        tid, q, evs, ready = ls.extract_turn_slice(items)
        self.assertEqual(tid, "u1")
        self.assertFalse(ready)
        self.assertEqual(len(evs), 0)

        # Pure-thinking turn splits each paragraph as an individual step (even with zero tool calls!)
        multi_para = (
            "**第一段：先分析根因**\n\n"
            "**第二段：核对锁和线程安全**\n\n"
            "**第三段：评估两种改法的副作用**\n\n"
            "正在写最后半句"  # live incomplete tail < 24 chars without punctuation: waits!
        )
        items.append({"id": "th1", "ord": 4, "kind": "thought", "ts": 1700000010, "live": True, "text": multi_para})
        tid, q, evs, ready = ls.extract_turn_slice(items)
        self.assertTrue(ready)
        self.assertEqual(len(evs), 3)
        self.assertTrue(all(e["kind"] == "thought" for e in evs))

        # Once the tail finishes a sentence, it becomes the 4th step
        items[-1]["text"] = multi_para + "，确认采用方案二。"
        tid, q, evs, ready = ls.extract_turn_slice(items)
        self.assertEqual(len(evs), 4)

        # Adding a real tool appends a 5th step
        items.append(_tool(5, name="wechat_read_chat", act="Read chat", detail="AAAI27"))
        tid, q, evs, ready = ls.extract_turn_slice(items)
        self.assertTrue(ready)
        self.assertEqual(len(evs), 5)

    def test_multi_post_inbox_and_wake_turn_ids_match_frontend_opener(self):
        # Multi-post board wake: turn_id anchors on the FIRST contiguous inbox item (matching app.js block.opener)
        items = [
            {"id": "u0", "ord": 1, "kind": "user", "text": "older"},
            {"id": "a0", "ord": 2, "kind": "agent", "text": "old reply"},
            {"id": "s1127p0", "ord": 3, "kind": "inbox", "sender": "agentix-lead", "text": "post 1"},
            {"id": "s1127p1", "ord": 4, "kind": "inbox", "sender": "bug-watch", "text": "post 2"},
            {"id": "s1127p2", "ord": 5, "kind": "inbox", "sender": "live-summary", "text": "post 3"},
            {"id": "th1", "ord": 6, "kind": "thought", "live": True, "text": "**Checking bug root cause**"},
        ]
        tid, q, evs, ready = ls.extract_turn_slice(items)
        self.assertEqual(tid, "s1127p0")
        self.assertTrue(ready)
        self.assertEqual(len(evs), 1)
        self.assertIn("post 1", q)
        self.assertIn("post 3", q)

        # Timer wake: turn_id anchors on the wake item itself
        wake_items = [
            {"id": "u0", "ord": 1, "kind": "user", "text": "older"},
            {"id": "w9", "ord": 2, "kind": "wake", "source": "timer"},
            _tool(3, name="run_command", act="Run", detail="check"),
        ]
        wtid, _, wevs, wready = ls.extract_turn_slice(wake_items)
        self.assertEqual(wtid, "w9")
        self.assertTrue(wready)
        self.assertEqual(len(wevs), 1)

    def test_dynamic_compression_respects_budget_for_large_batch(self):
        raw = [{"id": "u0", "ord": 0, "kind": "user", "text": "go"}] + [
            _tool(i, detail=f"item_{i}_" + "x" * 60, status="failed" if i == 17 else "done", output="err boom" if i == 17 else "")
            for i in range(1, 61)
        ]
        _, _, evs, _ = ls.extract_turn_slice(raw)
        text = ls.compress_events(evs, budget=1200)
        self.assertIn("本批共 60 步", text)
        self.assertIn("[失败]", text)
        self.assertLess(len(text), 1700)


class LiveSummaryManagerTest(unittest.TestCase):
    def test_presence_gate_and_logarithmic_catchup(self):
        active = {"s1": False}
        emitted = []
        calls = []
        done_ev = threading.Event()

        items = [{"id": "u1", "ord": 1, "kind": "user", "text": "查一下打包为什么失败"}]
        for i in range(1, 25):
            items.append(_tool(i, detail=f"step {i}"))

        def fake_llm(msg, config=None):
            calls.append(msg)
            n = len(calls)
            if n >= 4:
                done_ev.set()
            return f"第{n}阶段排查发现新线索"

        with tempfile.TemporaryDirectory() as td:
            mgr = ls.LiveSummaryManager(
                emit_fn=lambda sid, snap: emitted.append((sid, snap)),
                is_viewer_active_fn=lambda sid: active.get(sid, False),
                get_items_fn=lambda sid: items,
                state_path=os.path.join(td, "ls.json"),
                llm_fn=fake_llm,
                config_fn=lambda: {"base_url": "http://test", "api_key": "k"},
            )

            # While not in foreground: zero calls
            self.assertFalse(mgr.maybe_trigger("s1", items=items))
            self.assertEqual(len(calls), 0)

            # User opens session in foreground -> halving catch-up runs (24 -> 12 -> 6 -> 3 -> 3 = 4 calls)
            active["s1"] = True
            self.assertTrue(mgr.maybe_trigger("s1", items=items, force_wake=True))
            self.assertTrue(done_ev.wait(timeout=4.0), f"only got {len(calls)} calls")
            time.sleep(0.25)

            self.assertEqual(len(calls), 4)
            snap = mgr.snapshot("s1")
            self.assertIsNotNone(snap)
            self.assertEqual(len(snap["entries"]), 4)
            self.assertEqual(snap["entries"][0]["text"], "第1阶段排查发现新线索")
            self.assertEqual(snap["entries"][-1]["text"], "第4阶段排查发现新线索")

            # Persisted across manager restart
            mgr2 = ls.LiveSummaryManager(
                emit_fn=lambda sid, snap: None,
                is_viewer_active_fn=lambda sid: False,
                get_items_fn=lambda sid: items,
                state_path=os.path.join(td, "ls.json"),
                llm_fn=fake_llm,
                config_fn=lambda: {"base_url": "http://test", "api_key": "k"},
            )
            self.assertEqual(mgr2.snapshot("s1")["entries"][-1]["text"], "第4阶段排查发现新线索")


if __name__ == "__main__":
    unittest.main()
