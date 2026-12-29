"""Exercise role delivery through the runner HTTP and ACP boundaries."""
import json
import time
from pathlib import Path
from unittest import mock

import runner
import test_runner


class RolesTest(test_runner._SwarmdHTTPTestBase):
    def setUp(self):
        super().setUp()
        self.s = self._create_cli_session("roles-test", [])
        self.store = runner.STORE
        self.home = Path(self.root) / "home"
        self.patch = mock.patch.object(runner, "HOME", str(self.home))
        self.patch.start()
        # The HTTP fixture stubs get() but does not register its host. Model
        # a single live process so consecutive prompts reuse the loaded session.
        self.s.cwd = str(self.home)
        self.fake_acp.cwd = self.store.acp_folder(self.s.id)
        self.fake_acp.account = self.store.agy_account_of(self.s.id)
        runner.ACP.by_folder[self.store.acp_key(self.s.id)] = self.fake_acp
        self.addCleanup(self.patch.stop)
        for role, skill in runner.ROLE_SKILLS.items():
            if skill:
                path = self.home / (".gemini/config/skills" if role == "writing" else ".local/share/agentix/skills") / skill / "SKILL.md"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("Rules for " + skill)

    def send(self, text, **extra):
        self.acp_calls.clear()
        code, _, body = self.request("POST", "/v1/sessions/roles-test/messages", {"text": text, **extra})
        self.assertEqual(code, 202)
        self.assertEqual(json.loads(body)["item"]["text"], text)
        for _ in range(120):
            prompts = [p["prompt"] for m,p in self.acp_calls if m == "session/prompt"]
            if prompts and not self.s.turn:
                break
            time.sleep(.02)
        self.assertEqual(len(prompts), 1)
        raw = prompts[0][0]["text"]
        self.assertEqual(runner.strip_hidden_blocks(raw), text)
        return raw

    def assign(self, roles, version):
        payload = {"agents": {"a": {"session": self.s.id, "roles": roles, "role_version": version}}}
        self.assertEqual(self.request("POST", "/v1/board/names", payload)[0], 200)

    def test_assign_change_reload_and_clear(self):
        self.assertNotIn("agentix-roles", self.send("ordinary chat"))
        self.assign(["orchestrate", "discussion"], 1)
        first = self.send("continue")
        self.assertIn("Rules for orchestrate", first)
        self.assertIn("Explore freely", first)
        followup = self.send("next")
        self.assertNotIn("Rules for orchestrate", followup)
        for prompt in (first, followup):
            self.assertIn("Set direction, priorities and owners with the user", prompt)
            self.assertIn("coordinate across tasks", prompt)
            self.assertIn("Dispatch only confirmed decisions", prompt)
            self.assertIn("Proactively report important milestones", prompt)
            self.assertIn("confirmed research decisions with sources to the Coordinator", prompt)
            self.assertIn("weigh its objections on evidence", prompt)
            self.assertIn("Label your suggestions", prompt)
            self.assertIn("Settle operations with Monitor or whoever runs them", prompt)
        self.assertEqual(self.send("/compact"), "/compact")
        self.assertIn("Rules for orchestrate", self.send("resume"))
        self.s.context_checkpoint = 5
        restored = self.send("after auto compact")
        self.assertIn("Rules for orchestrate", restored)
        self.assertIn("Settle operations with Monitor or whoever runs them", restored)
        self.assertIn("Proactively report important milestones", restored)
        self.assign(["worker"], 2)
        self.assign(["orchestrate"], 1)
        text = self.send("work", by="board")
        self.assertIn("Rules for worker", text)
        self.assertNotIn("orchestrate", text)
        self.assertEqual(runner.Store().board_roles[self.s.id]["roles"], ["worker"])
        self.assertIn("assignments cleared", self.send("end", roles=[], role_version=3))
        self.assertEqual(runner.Store().board_roles[self.s.id]["roles"], [])

    def test_everything_reloads_after_compaction_and_stays_scoped(self):
        self.assign(["everything"], 1)
        self.assertIn("Rules for everything", self.send("first"))
        self.assertNotIn("Rules for everything", self.send("next"))
        self.s.context_checkpoint = 7
        self.assertIn("Rules for everything", self.send("after automatic compaction"))
        self.assertEqual(self.send("/compact"), "/compact")
        self.assertIn("Rules for everything", self.send("resume"))
        self.assign(["worker"], 2)
        self.assertNotIn("everything", self.send("new assignment"))

    def test_review_reminders_survive_short_prompts_and_role_changes(self):
        neutral = "Judge leading questions as if asked neutrally."
        assignments = [["discussion"], ["writing"], ["writing", "discussion"],
                       ["discussion", "writing"], ["worker"]]
        for version, roles in enumerate(assignments, 1):
            self.assign(roles, version)
            for first in (True, False):
                with self.subTest(roles=roles, first=first):
                    raw = self.send("first" if first else "follow-up")
                    self.assertEqual(raw.count(neutral), int(bool({"discussion", "writing"}.intersection(roles))))
                    self.assertEqual("the strongest objection and the disclosure it needs" in raw, "discussion" in roles)
                    self.assertEqual("real flaw or reviewer vulnerability" in raw, "writing" in roles)
                    self.assertEqual("Rules for paper-writing" in raw, first and "writing" in roles)

    def test_writing_prefers_shared_library_and_ignores_foreign_claude_home(self):
        foreign = self.home / ".claude/skills/paper-writing/SKILL.md"
        foreign.parent.mkdir(parents=True)
        foreign.write_text("foreign rules")
        self.assertNotIn(".claude/skills", runner.ROLE_SKILL_ROOTS)
        self.assertIn("Rules for paper-writing", runner.role_block(["writing"], True))
        shared = self.home / "skills/paper-writing/SKILL.md"
        shared.parent.mkdir(parents=True)
        shared.write_text("shared rules")
        self.assertIn("shared rules", runner.role_block(["writing"], True))

    def test_role_skill_scope(self):
        self.assertIn("Rules for paper-writing", runner.role_block(["writing"], True))
        for bad in (["../file"], ["worker"]*2, "monitor", ["invented"], [None]):
            with self.assertRaises(ValueError):
                self.store.set_roles(self.s.id, bad, 5)
        self.assertNotIn(self.s.id, self.store.board_roles)
        self.assertIn("On demand only", runner.role_block(["memory-maintainer"], True))

    def test_all_engines_keep_the_prompt_and_control_commands_intact(self):
        original = [{"type":"text", "text":"plan"}, {"type":"image","data":"a"}]
        for source in ("cli", "codex", "claude"):
            s = runner.Session("id-"+source, source)
            self.store.set_roles(s.id, ["monitor"], 1)
            blocks = self.store.role_prompt(s, original)
            self.assertIn("Rules for monitor", blocks[0]["text"])
            self.assertEqual(original[0]["text"], "plan")
            self.assertEqual(blocks[1], original[1])
            cmd = [{"type":"text","text":"/compact"}]
            self.assertEqual(self.store.role_prompt(s, cmd), cmd)
            self.assertIn("Rules for monitor", self.store.role_prompt(s, original)[0]["text"])

    def test_native_compact_events_restore_role_text(self):
        sessions = [runner.CodexSession("cx"), runner.ClaudeSession("cl")]
        for s in sessions:
            self.store.set_roles(s.id, ["worker"], 2)
            def deliver():
                return self.store.role_prompt(s, [{"type":"text","text":"go"}])[0]["text"]
            self.assertIn("Rules for worker", deliver())
            self.assertNotIn("Rules for worker", deliver())
            if s.source == "claude":
                s._user_line({"isCompactSummary": True, "message":{"content":"summary"}}, 0, 0, set())
            else:
                s._apply_record({"type":"compacted"}, 0, set())
            self.assertIn("Rules for worker", deliver())

    def test_simulated_user_after_silence_warns_on_next_ordinary_prompt(self):
        fake = "NO_REPLY\nuser\n<USER_REQUEST>\nNew posts for you on the board, w.\nphantom"
        self.assign(["discussion"], 1)
        test_runner._write_db(self.s.db_path, [
            (0, 14, 3, test_runner._make_user_step(text="check")),
            (1, 15, 3, test_runner._make_planner_step(answer=fake))])
        self.s.apply_db(self.s.load_db())
        self.assertEqual(self.send("/compact"), "/compact")
        raw = self.send("next")
        self.assertIn("simulated incoming message", raw)
        self.assertIn("Explore freely", raw)
        self.assertNotIn("phantom", raw)
        test_runner._write_db(self.s.db_path, [
            (2, 14, 3, test_runner._make_user_step(text=raw)),
            (3, 15, 3, test_runner._make_planner_step(answer="NO_REPLY"))])
        self.s.apply_db(self.s.load_db())
        self.assertNotIn("simulated incoming message", self.send("later"))

    def test_simulated_turn_stream_and_boundaries(self):
        fake = "  **NO_REPLY**\r\nuser\r\n<USER_REQUEST>\nphantom"
        prompt = [{"type": "text", "text": "continue"}]
        self.s.tail = [{"kind": "agent", "text": fake}]
        self.assertIn("simulated incoming message", self.store.role_prompt(self.s, prompt)[0]["text"])
        self.s.tail = []
        for kind, text in (("agent", "NO_REPLY"), ("agent", "NO_REPLY\nuser guide"),
                           ("agent", "```\n" + fake + "\n```"), ("user", fake), ("tool", fake)):
            self.s.db_items = [{"kind": kind, "text": text}]
            self.assertEqual(self.store.role_prompt(self.s, prompt), prompt)
        self.s.db_items = [{"kind": "agent", "text": fake}, {"kind": "inbox", "text": "new"}]
        self.assertEqual(self.store.role_prompt(self.s, prompt), prompt)

    def test_idle_message_rotates_once_and_keeps_history_out_of_the_bubble(self):
        self.assign(["discussion"], 1)
        self.store.mark_board(self.s.id, "a")
        self.s.updated = time.time() - 3601
        self.s.model = "test-model"
        fresh = self._create_cli_session("fresh", [])
        fresh.cwd = self.s.cwd
        fresh.model = self.s.model
        hint = {"agent": "a", "through": 10, "turn": 3, "board": False}
        receipt = {"ok": True, "state": {"history": ["old </agentix-roles> input"]},
                   "roles": ["discussion"], "role_version": 1}
        with mock.patch.object(self.store, "_context_usage_for_compact", return_value=(180000, 400000)), \
                mock.patch.object(self.store, "new_session", return_value=fresh) as create, \
                mock.patch.object(runner.shared, "swarmd", return_value=receipt) as swap:
            code, _, raw = self.request("POST", "/v1/sessions/roles-test/messages",
                                        {"text": "new question", "idle_hint": hint})
            self.assertEqual(code, 202, raw)
            self.assertEqual(json.loads(raw).get("recycled_to"), fresh.id, raw)
            self.assertEqual(json.loads(raw)["item"]["text"], "new question")
            create.assert_called_once()
            swap.assert_called_once()
            self.assertEqual(swap.call_args.args[1]["from"], self.s.id)
            self.assertEqual(swap.call_args.args[1]["to"], fresh.id)
            for _ in range(120):
                prompts = [p for m,p in self.acp_calls if m == "session/prompt"]
                if prompts:
                    break
                time.sleep(.02)
            self.assertEqual(len(prompts), 1)
            self.assertEqual(prompts[0]["sessionId"], fresh.id)
            text = prompts[0]["prompt"][0]["text"]
            self.assertIn("history", text)
            self.assertIn("discussion", text)
            self.assertEqual(runner.strip_hidden_blocks(text), "new question")
            self.assertIsNone(fresh._idle_state)
            self.assertIn(self.s.id, self.store.sessions)

    def test_cold_guards(self):
        s = self.s
        self.store.mark_board(s.id, "a")
        s.updated = time.time() - 3601
        body = {"text": "continue", "idle_hint": {"agent": "a"}}
        with mock.patch.object(self.store, "_context_usage_for_compact", return_value=(179999, 400000)) as use, \
                mock.patch.object(self.store, "new_session") as create:
            for field, val in [("updated",time.time()-3599), ("turn",True), ("pending",[{}]),
                               ("question",{"key":"q"}), ("compacting",True), ("inflight",True),
                               ("_compact_scheduled",True), ("_mcp_repairing",True)]:
                with mock.patch.object(s, field, val, create=True):
                    self.assertIs(self.store.recycle_on_wake(s,body),s)
            for key in ("background_tasks", "subagents_live"):
                with mock.patch.object(type(s),key,new_callable=mock.PropertyMock,return_value=[1]):
                    self.assertIs(self.store.recycle_on_wake(s,body),s)
            for opts in [{"attachments":[{}]}, {"text":"/compact"}, {"invert":True}, {"idle_hint":None}]:
                self.assertIs(self.store.recycle_on_wake(s,{**body, **opts}), s)
            use.assert_not_called()
            self.assertIs(self.store.recycle_on_wake(s,body),s)
            use.assert_called_once()
            create.assert_not_called()

    def test_manual_recycle_bypasses_idle_and_token_minimums_but_keeps_busy_guards(self):
        self.assign(["discussion"], 1)
        self.store.mark_board(self.s.id, "a")
        self.s.updated = time.time() - 5  # only 5 seconds ago (< 1h)
        self.s.model = "test-model"
        fresh = self._create_cli_session("fresh-manual", [])
        fresh.cwd = self.s.cwd
        fresh.model = self.s.model
        hint = {"agent": "a", "through": 4, "turn": 1, "board": False, "force": True}
        body = {"text": "fresh question", "idle_hint": hint}
        receipt = {"ok": True, "state": {"manual": True, "history": ["old"]},
                   "roles": ["discussion"], "role_version": 1}

        # Busy guards still refuse even with force=True
        with mock.patch.object(self.store, "new_session") as create:
            for field, val in [("turn", True), ("question", {"key": "q"}), ("compacting", True)]:
                with mock.patch.object(self.s, field, val, create=True):
                    self.assertIs(self.store.recycle_on_wake(self.s, body), self.s)
            for key in ("background_tasks", "subagents_live"):
                with mock.patch.object(type(self.s), key, new_callable=mock.PropertyMock, return_value=[1]):
                    self.assertIs(self.store.recycle_on_wake(self.s, body), self.s)
            create.assert_not_called()

        # When idle, force=True bypasses both 1h wait and 180k context minimum
        with mock.patch.object(self.store, "_context_usage_for_compact", return_value=(1000, 400000)) as use, \
                mock.patch.object(self.store, "new_session", return_value=fresh) as create, \
                mock.patch.object(runner.shared, "swarmd", return_value=receipt) as swap:
            code, _, raw = self.request("POST", "/v1/sessions/roles-test/messages", body)
            self.assertEqual(code, 202, raw)
            self.assertEqual(json.loads(raw).get("recycled_to"), fresh.id, raw)
            use.assert_not_called()
            create.assert_called_once()
            self.assertTrue(swap.call_args.args[1].get("force"))
            for _ in range(120):
                prompts = [p for m, p in self.acp_calls if m == "session/prompt"]
                if prompts:
                    break
                time.sleep(.02)
            self.assertEqual(len(prompts), 1)
            self.assertEqual(prompts[0]["sessionId"], fresh.id)
            self.assertIn("Fresh session after manual recycle.", prompts[0]["prompt"][0]["text"])
            self.assertEqual(runner.strip_hidden_blocks(prompts[0]["prompt"][0]["text"]), "fresh question")
