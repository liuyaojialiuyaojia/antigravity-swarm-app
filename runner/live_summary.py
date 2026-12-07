"""Incremental Chinese live summary beside the working Agent avatar.

Design:
- Triggers for both tool calls and pure-thinking turns (counting each thought paragraph as one step
  so long multi-paragraph reasoning chains keep updating smoothly).
- Strictly single-line beside the 32 pt avatar (never wraps to 2 lines): prompt targets 14–19 CJK
  chars (<= 20 hard target) to utilize iPhone's full ~21-char single-line width, and post-generation
  gating enforces <= 20.5 CJK width via semantic first-clause extraction or a fast lightweight
  compression pass so iPhone 390 pt displays complete, informative phrases without ellipsis.
- Viewport-gated: while no device has this agent's `.live-avatar` visible in the foreground
  (`STORE.presence` `live_sessions`), zero LLM calls are made and events accumulate behind `cursor`.
- Logarithmic decay catch-up: when the user opens a session with a backlog of N unsummarized events,
  batches halve the backlog (`N // 2`, capped so even huge backlogs finish in <= 6 summaries),
  giving coarse early context and fine recent detail.
- Dynamic character budget keeps both 3-event and 50-event batches around ~1,200 chars (~900 tokens)
  so latency stays ~0.8-1.5 s and cost stays ~$0.0001/call.

Optional config: ~/.local/share/agentix/llm.json
  {"base_url": "https://api.example.com/v1", "api_key": "...", "model": "...", "fallback_model": "..."}
When absent, live summaries are silently disabled with zero external calls.
Standard library only, Python 3.9 compatible.
"""

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request

PRIMARY_MODEL = "openrouter/deepseek/deepseek-v4.1-flash"
FALLBACK_MODEL = "openrouter/qwen/qwen3.8-flash"
TIMEOUT_SECONDS = 5.0
DAILY_BUDGET_USD = 1.0  # safety fuse (~7 CNY/day; real foreground on-demand spend is ~$0.02-0.04/day)

NORMAL_STEP = 3          # events per summary while actively watching at the live tail
CATCHUP_THRESHOLD = 6    # backlogs > 6 switch to halving catch-up
MAX_TAIL_REMAINING = 48  # caps catch-up to <= 6 summaries (48 -> 24 -> 12 -> 6 -> 3 -> 0)
LIVE_DEBOUNCE_SEC = 5.0
URGENT_DEBOUNCE_SEC = 2.5
IDLE_FLUSH_SEC = 18.0
MAX_ENTRIES = 10
MAX_STORED_SESSIONS = 60
EVENT_BUDGET_CHARS = 1200

BOILERPLATE_TOOLS = frozenset(("ToolSearch", "Skill", "tool_search"))

SINGLE_LINE_MAX_WIDTH = 20.5  # utilizes iPhone 390pt/402pt full single-line width (~21 CJK chars) without ellipsis

SYSTEM_PROMPT = (
    "把 Agent 最近几步操作浓缩成一条单行中文短句，显示在聊天界面 Agent 头像右侧，让用户扫一眼就明白最新进展与具体发现。\n\n"
    "硬性要求：\n"
    "- 头像右侧只有单行空间，理想长度 14–19 个汉字（英文/数字按半字算），绝对不能超过 20 个汉字。\n"
    "- 充分利用这十几个字，把「动作 + 具体对象/发现或结论」说清楚，别写成空洞的七八字电报；但只说最核心的一件事，一句完整说完，不要补“准备/即将做下一步”。\n"
    "- 头像本身是主语，用自然口语的中文动词短句，不带主语、不加句号引号，别用“正在”机械开头。\n"
    "- 站在提问者视角说人话：保留最有助于理解进展的具体对象、关键数字、发现或卡点，不要堆砌只有底层代码才懂的内部代号。\n"
    "- 对照已显示过的摘要只推进新进展，不重复上一条；若无实质新变化，严格只输出 SKIP。"
)

COMPRESS_PROMPT = (
    "把下面这条过长的状态摘要压缩成一条 14–18 个汉字的单行中文短句（绝对不超过 19 个汉字，英文/数字按半字算）。\n"
    "要求：保留最核心的一个进展与关键结论，去掉次要细节或多余分句，自然完整说完，不加句号引号，不要截断成半句话。只输出压缩后的这一句。"
)

_spend = {"day": "", "usd": 0.0}
_spend_lock = threading.Lock()


def config_path():
    return os.path.join(os.path.expanduser("~"), ".local", "share", "agentix", "llm.json")


def load_config(path=None):
    try:
        with open(path or config_path(), encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict) or not raw.get("api_key") or not raw.get("base_url"):
        return None
    out = {"base_url": str(raw["base_url"]).rstrip("/"), "api_key": str(raw["api_key"])}
    if raw.get("model"):
        out["model"] = str(raw["model"])
    if raw.get("fallback_model"):
        out["fallback_model"] = str(raw["fallback_model"])
    return out


def cjk_width(text):
    """Visual width in CJK character units (CJK = 1.0, ASCII = 0.60)."""
    w = 0.0
    for ch in str(text or ""):
        w += 1.0 if ord(ch) > 127 else 0.60
    return round(w, 2)


def clean_summary_text(text):
    """Strip wrappers, numbering, and trailing punctuation from raw model output."""
    lines = [ln.strip() for ln in str(text or "").splitlines() if ln.strip()]
    if not lines:
        return ""
    clean = lines[0].strip("「」『』\"'`。.!！?？-•* ")
    clean = re.sub(r"^\d{1,2}[.、):：]\s*", "", clean).strip()
    if not clean or clean.upper() == "SKIP":
        return "SKIP" if clean.upper() == "SKIP" else ""
    return clean


def first_complete_clause(clean, max_width=SINGLE_LINE_MAX_WIDTH, min_width=8.0):
    """Return a semantically complete leading clause if the text concatenated two clauses."""
    for sep in ("。", "！", "？", "；", ";", "，", ","):
        if sep in clean:
            head = clean.split(sep, 1)[0].strip("，,、；;：: ")
            if min_width <= cjk_width(head) <= max_width:
                return head
    return ""


def clamp_summary(text, max_width=SINGLE_LINE_MAX_WIDTH):
    """Enforce the strict single-line visual width budget without mid-word breaks when possible."""
    clean = clean_summary_text(text)
    if not clean or clean == "SKIP":
        return clean
    if cjk_width(clean) <= max_width:
        return clean
    clause = first_complete_clause(clean, max_width=max_width)
    if clause:
        return clause
    if "、" in clean:
        head = clean.split("、", 1)[0].strip("，,、；;：: ")
        if 8.0 <= cjk_width(head) <= max_width:
            return head
    out = []
    w = 0.0
    limit = max_width - 0.8
    for ch in clean:
        dw = 1.0 if ord(ch) > 127 else 0.60
        if w + dw > limit:
            break
        out.append(ch)
        w += dw
    return "".join(out).rstrip("，,、；;：:的并和与 ") + "…"


def _bigrams(text):
    s = re.sub(r"\s+", "", str(text or "").lower())
    if len(s) < 2:
        return {s} if s else set()
    return {s[i : i + 2] for i in range(len(s) - 1)}


def is_near_duplicate(prev_text, new_text, threshold=0.72):
    if not prev_text or not new_text:
        return False
    a, b = _bigrams(prev_text), _bigrams(new_text)
    if not a or not b:
        return False
    return (len(a & b) / float(len(a | b))) > threshold


def next_batch_size(backlog, step=NORMAL_STEP, threshold=CATCHUP_THRESHOLD, max_tail=MAX_TAIL_REMAINING):
    """How many events to consume in the next catch-up / live batch.

    - backlog <= 0: 0
    - backlog <= threshold (6): min(backlog, step) (3)
    - backlog > threshold: halve the backlog (`backlog // 2`), or eat `backlog - max_tail` first
      when backlog > max_tail * 2 so even 500-step backlogs converge in <= 6 summaries.
    """
    n = int(backlog or 0)
    if n <= 0:
        return 0
    if n <= threshold:
        return min(n, step)
    if n > max_tail * 2:
        return n - max_tail
    return max(step, n // 2)


def _norm_tool_name(tool):
    raw = str((tool or {}).get("name") or "")
    if "__" in raw:
        raw = raw.rsplit("__", 1)[-1]
    if "/" in raw:
        raw = raw.rsplit("/", 1)[-1]
    return raw


def _is_boilerplate_tool(item):
    if item.get("kind") != "tool":
        return False
    name = _norm_tool_name(item.get("tool"))
    return name in BOILERPLATE_TOOLS


def _thought_paragraphs(text, is_live=False):
    """Split a thought item into individual paragraph steps (matching app.js thoughtLines).

    A long reasoning chain with 7-8 paragraphs counts each paragraph as one step so live_summary
    keeps advancing smoothly during 1-2 minute pure-thinking stretches.
    """
    raw = str(text or "").strip()
    if not raw:
        return []
    blocks = [b.strip() for b in re.split(r"\n\s*\n+", raw) if b.strip()]
    out = []
    for idx, block in enumerate(blocks):
        clean = " ".join(re.sub(r"\*\*([^*]+)\*\*", r"\1", block).split())
        if not clean:
            continue
        if is_live and idx == len(blocks) - 1:
            is_bold_heading = block.startswith("**") and "**" in block[2:]
            if not is_bold_heading and len(clean) < 24 and not re.search(r"[。.!?！？]", clean):
                continue
        elif len(clean) < 4:
            continue
        out.append(clean[:200])
    return out


def extract_turn_slice(items):
    """Return (turn_id, user_query, effective_events, has_meaningful_step) for the latest active turn.

    Anchored on the most recent turn opener (`user`, `wake`, or `inbox`). When multiple consecutive
    `inbox` posts arrive in one wake (e.g. `s1127p0`, `s1127p1`, `s1127p2`), `turn_id` anchors on
    the FIRST post in that contiguous group to match `app.js`'s grouped `.turn-source` `block.opener`.
    Counts both non-boilerplate tool calls and individual thought paragraphs as steps, so pure-thinking
    turns and long multi-paragraph reasoning chains trigger incremental live summaries too.
    """
    if not items:
        return "", "", [], False
    last_opener_idx = -1
    for i in range(len(items) - 1, -1, -1):
        kind = items[i].get("kind")
        if kind in ("user", "inbox", "wake"):
            last_opener_idx = i
            break
    if last_opener_idx < 0:
        return "", "", [], False

    anchor_idx = last_opener_idx
    if items[last_opener_idx].get("kind") == "inbox":
        while anchor_idx > 0 and items[anchor_idx - 1].get("kind") == "inbox" and not items[anchor_idx - 1].get("brief"):
            anchor_idx -= 1

    anchor = items[anchor_idx]
    turn_id = str(anchor.get("id") or anchor.get("ord") or "")
    if anchor_idx < last_opener_idx:
        q_parts = [
            " ".join(str(items[j].get("text") or "").split())[:100]
            for j in range(anchor_idx, last_opener_idx + 1)
            if items[j].get("text")
        ]
        user_query = " / ".join(q_parts)[:220]
    else:
        user_query = " ".join(str(anchor.get("text") or anchor.get("source") or "").split())[:220]

    events = []
    tail = items[last_opener_idx + 1 :]
    for idx_it, it in enumerate(tail):
        kind = it.get("kind")
        if kind == "tool":
            if _is_boilerplate_tool(it):
                continue
            t = it.get("tool") or {}
            act_raw = t.get("act")
            if isinstance(act_raw, (list, tuple)) and act_raw:
                act = str(act_raw[0] or "")
            else:
                act = str(act_raw or t.get("verb") or _norm_tool_name(t) or "Tool")
            detail = " ".join(str(t.get("detail") or t.get("summary") or "").split())
            status = str(t.get("status") or "")
            out_snip = " ".join(str(t.get("output") or t.get("error") or "").split())
            events.append({
                "id": str(it.get("id") or ""),
                "kind": "tool",
                "ts": float(it.get("ts") or 0.0),
                "act": act[:48],
                "detail": detail[:120],
                "status": status,
                "output": out_snip[:140],
                "urgent": status in ("failed", "error"),
            })
        elif kind == "thought":
            is_live = bool(it.get("live")) and idx_it == len(tail) - 1
            base_id = str(it.get("id") or "")
            ts = float(it.get("ts") or 0.0)
            for p_idx, para in enumerate(_thought_paragraphs(it.get("text"), is_live=is_live)):
                events.append({
                    "id": f"{base_id}:p{p_idx}" if base_id else f"th:{idx_it}:p{p_idx}",
                    "kind": "thought",
                    "ts": ts,
                    "text": para,
                    "urgent": False,
                })
    return turn_id, user_query, events, bool(events)


def compress_events(events, budget=EVENT_BUDGET_CHARS):
    """Render a batch of 1..N events into a fixed-budget compact text block."""
    if not events:
        return ""
    n = len(events)
    if n <= 6:
        lines = []
        per = max(120, budget // n)
        for ev in events:
            if ev["kind"] == "thought":
                lines.append("思考: " + ev["text"][: min(180, per)])
            else:
                tag = " [失败]" if ev.get("status") in ("failed", "error") else ""
                base = ev["act"] + (": " + ev["detail"][:90] if ev.get("detail") else "") + tag
                if ev.get("output"):
                    base += " -> " + ev["output"][:100]
                lines.append("工具: " + base[:per])
        return "\n".join(lines)

    # Large catch-up batch (e.g., 12..100 events): prioritize failures, thoughts, and evenly spaced tools
    max_lines = min(n, 36)
    chosen_idx = set()
    # Always keep first, last, and any failed steps
    chosen_idx.add(0)
    chosen_idx.add(n - 1)
    for i, ev in enumerate(events):
        if ev.get("urgent") and len(chosen_idx) < max_lines:
            chosen_idx.add(i)
    # Fill remaining slots evenly across the span
    if len(chosen_idx) < max_lines:
        need = max_lines - len(chosen_idx)
        for k in range(need):
            idx = int((k + 0.5) * n / need)
            chosen_idx.add(min(n - 1, idx))
    indices = sorted(chosen_idx)[:max_lines]
    per = max(28, (budget - 40) // max(1, len(indices)))
    lines = ["（本批共 %d 步，已压缩关键节点）" % n]
    for i in indices:
        ev = events[i]
        if ev["kind"] == "thought":
            lines.append("- 思考: " + ev["text"][:per])
        else:
            tag = "[失败] " if ev.get("status") in ("failed", "error") else ""
            body = tag + ev["act"] + (" " + ev["detail"] if ev.get("detail") else "")
            if ev.get("urgent") and ev.get("output"):
                body += " -> " + ev["output"]
            lines.append("- " + body[:per])
    return "\n".join(lines)


def build_user_message(user_query, history, prior_events, batch_events):
    parts = []
    if user_query:
        parts.append("用户刚才问的：" + user_query)
    if history:
        parts.append("已显示过的摘要（旧→新）：\n" + "\n".join("%d. %s" % (i + 1, s) for i, s in enumerate(history[-6:])))
    else:
        parts.append("已显示过的摘要：（无）")
    if prior_events:
        parts.append("较早操作（背景）：\n" + compress_events(prior_events[-4:], budget=420))
    parts.append("新增操作：\n" + compress_events(batch_events, budget=EVENT_BUDGET_CHARS))
    return "\n\n".join(parts)


def _check_budget():
    today = time.strftime("%Y-%m-%d")
    with _spend_lock:
        if _spend["day"] != today:
            _spend.update(day=today, usd=0.0)
        return _spend["usd"] < DAILY_BUDGET_USD


def _record_spend(cost_usd):
    if not cost_usd or cost_usd < 0:
        return
    today = time.strftime("%Y-%m-%d")
    with _spend_lock:
        if _spend["day"] != today:
            _spend.update(day=today, usd=0.0)
        _spend["usd"] += float(cost_usd)


def _request_chat(cfg, model, system_prompt, user_content, max_tokens, temperature, open_fn, timeout):
    body = {
        "model": model,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
    }
    if model.startswith("openrouter/"):
        body["reasoning"] = {"effort": "none"}
    elif model.startswith("gemini/"):
        body["reasoning_effort"] = "none"
    req = urllib.request.Request(
        cfg["base_url"] + "/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + cfg["api_key"],
            "Content-Type": "application/json",
            "User-Agent": "agentix-live-summary/1",
        },
    )
    with open_fn(req, timeout=timeout) as resp:
        doc = json.load(resp)
    usage = doc.get("usage") or {}
    _record_spend(float(usage.get("cost") or 0.00012))
    return (((doc.get("choices") or [{}])[0].get("message") or {}).get("content") or "")


def call_llm(user_message, config=None, models=None, opener=None, timeout=TIMEOUT_SECONDS):
    """Call primary small model with fast fallback and strict single-line post-generation guard."""
    cfg = config or load_config()
    if not cfg or not _check_budget():
        return None
    if models is None:
        primary = cfg.get("model") or PRIMARY_MODEL
        fallback = cfg.get("fallback_model") or FALLBACK_MODEL
        models = (primary, fallback) if fallback and fallback != primary else (primary,)
    open_fn = opener or urllib.request.urlopen
    for model in models:
        try:
            raw = _request_chat(cfg, model, SYSTEM_PROMPT, user_message, 64, 0.2, open_fn, timeout)
            clean = clean_summary_text(raw)
            if not clean:
                continue
            if clean == "SKIP" or cjk_width(clean) <= SINGLE_LINE_MAX_WIDTH:
                return clean
            clause = first_complete_clause(clean, max_width=SINGLE_LINE_MAX_WIDTH)
            if clause:
                return clause
            # Lightweight single-shot compression pass when the model overshoots without a clean clause break.
            compressed = ""
            try:
                comp_raw = _request_chat(cfg, model, COMPRESS_PROMPT, clean, 44, 0.1, open_fn, min(timeout, 3.5))
                comp_clean = clean_summary_text(comp_raw)
                if comp_clean and comp_clean != "SKIP":
                    compressed = comp_clean
                    if cjk_width(compressed) <= SINGLE_LINE_MAX_WIDTH:
                        return compressed
            except (OSError, ValueError, urllib.error.URLError, KeyError, IndexError):
                pass
            return clamp_summary(compressed or clean, max_width=SINGLE_LINE_MAX_WIDTH)
        except (OSError, ValueError, urllib.error.URLError, KeyError, IndexError):
            continue
    return None


class LiveSummaryManager:
    """Presence-gated, logarithmic-decay incremental summary coordinator for runner.py."""

    def __init__(self, emit_fn, is_viewer_active_fn, get_items_fn, state_path=None, llm_fn=None, config_fn=None):
        self._emit = emit_fn
        self._is_viewer_active = is_viewer_active_fn
        self._get_items = get_items_fn
        self._state_path = state_path
        self._llm = llm_fn or call_llm
        self._load_config = config_fn or load_config
        self._lock = threading.Lock()
        self._sessions = {}  # sid -> {"turn_id", "cursor", "seq", "entries", "last_call", "last_event", "in_flight", "updated"}
        self._load_state()

    def _load_state(self):
        if not self._state_path:
            return
        try:
            with open(self._state_path, encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict):
            return
        for sid, data in raw.items():
            if not isinstance(data, dict):
                continue
            entries = [e for e in (data.get("entries") or []) if isinstance(e, dict) and e.get("text")][-MAX_ENTRIES:]
            self._sessions[sid] = {
                "turn_id": str(data.get("turn_id") or ""),
                "cursor": int(data.get("cursor") or 0),
                "seq": int(data.get("seq") or len(entries)),
                "entries": entries,
                "last_call": 0.0,
                "last_event": 0.0,
                "in_flight": False,
                "updated": float(data.get("updated") or 0.0),
            }

    def _save_state_locked(self):
        if not self._state_path:
            return
        # Keep only the most recently updated sessions to bound file size
        items = sorted(self._sessions.items(), key=lambda kv: kv[1].get("updated", 0.0), reverse=True)[:MAX_STORED_SESSIONS]
        payload = {
            sid: {
                "turn_id": st["turn_id"],
                "cursor": st["cursor"],
                "seq": st["seq"],
                "entries": st["entries"][-MAX_ENTRIES:],
                "updated": st["updated"],
            }
            for sid, st in items
            if st["entries"] or st["turn_id"]
        }
        try:
            os.makedirs(os.path.dirname(self._state_path), exist_ok=True)
            tmp = self._state_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False)
            os.replace(tmp, self._state_path)
        except OSError:
            pass

    def snapshot(self, sid):
        with self._lock:
            st = self._sessions.get(sid)
            if not st or not st["entries"]:
                return None
            return {
                "turn_id": st["turn_id"],
                "entries": list(st["entries"]),
            }

    def maybe_trigger(self, sid, items=None, force_wake=False):
        """Evaluate whether `sid` should start an async summary batch now. Non-blocking."""
        if not sid or not self._is_viewer_active(sid):
            return False
        if items is None:
            items = self._get_items(sid)
        if not items:
            return False
        turn_id, user_query, events, has_tool = extract_turn_slice(items)
        if not turn_id or not has_tool or not events:
            return False

        now_m = time.monotonic()
        with self._lock:
            st = self._sessions.get(sid)
            if st is None or st["turn_id"] != turn_id:
                st = {
                    "turn_id": turn_id,
                    "cursor": 0,
                    "seq": (st["seq"] if st else 0),
                    "entries": [],
                    "last_call": 0.0,
                    "last_event": now_m,
                    "in_flight": False,
                    "updated": time.time(),
                }
                self._sessions[sid] = st
            if st["in_flight"]:
                return False
            if st["cursor"] > len(events):
                st["cursor"] = len(events)
            backlog = len(events) - st["cursor"]
            if backlog <= 0:
                return False

            st["last_event"] = now_m
            since_call = now_m - st["last_call"]
            catching_up = backlog > CATCHUP_THRESHOLD
            first_kick = st["cursor"] == 0 and backlog >= 1
            has_urgent = any(ev.get("urgent") for ev in events[st["cursor"] :])

            if catching_up or force_wake:
                ready = True
            elif first_kick:
                ready = since_call >= 0.5
            elif has_urgent:
                ready = since_call >= URGENT_DEBOUNCE_SEC
            elif backlog >= NORMAL_STEP:
                ready = since_call >= LIVE_DEBOUNCE_SEC
            else:
                ready = since_call >= IDLE_FLUSH_SEC

            if not ready:
                return False

            batch_n = next_batch_size(backlog)
            if batch_n <= 0:
                return False

            start_idx = st["cursor"]
            end_idx = start_idx + batch_n
            prior = events[max(0, start_idx - 4) : start_idx]
            batch = events[start_idx:end_idx]
            history = [e["text"] for e in st["entries"]]
            st["in_flight"] = True
            st["last_call"] = now_m

        t = threading.Thread(
            target=self._run_batch,
            args=(sid, turn_id, user_query, history, prior, batch, end_idx),
            daemon=True,
        )
        t.start()
        return True

    def _run_batch(self, sid, turn_id, user_query, history, prior, batch, end_idx):
        try:
            msg = build_user_message(user_query, history, prior, batch)
            cfg = self._load_config()
            if not cfg:
                return
            text = self._llm(msg, config=cfg)
            emit_snap = None
            with self._lock:
                st = self._sessions.get(sid)
                if not st or st["turn_id"] != turn_id:
                    return
                if text is not None:
                    st["cursor"] = max(st["cursor"], end_idx)
                    st["updated"] = time.time()
                    if text != "SKIP":
                        prev_text = st["entries"][-1]["text"] if st["entries"] else ""
                        if not is_near_duplicate(prev_text, text):
                            st["seq"] += 1
                            st["entries"].append({
                                "seq": st["seq"],
                                "ts": round(time.time(), 3),
                                "text": text,
                            })
                            if len(st["entries"]) > MAX_ENTRIES:
                                st["entries"] = st["entries"][-MAX_ENTRIES:]
                            emit_snap = {"turn_id": st["turn_id"], "entries": list(st["entries"])}
                    self._save_state_locked()
            if emit_snap is not None:
                self._emit(sid, emit_snap)
        finally:
            with self._lock:
                st = self._sessions.get(sid)
                ours = bool(st and st["turn_id"] == turn_id)
                if ours:
                    st["in_flight"] = False
            # If still viewing and backlog remains, pipeline-prefetch the next catch-up batch. Asked outside
            # self._lock: it takes the Store lock, and Session.page holds that lock while it calls snapshot(),
            # which takes self._lock (the two deadlocked the whole runner, 2026-12-07).
            continue_catchup = ours and self._is_viewer_active(sid)
            if continue_catchup:
                items = self._get_items(sid)
                if items:
                    tid, _, evs, has_tool = extract_turn_slice(items)
                    if tid == turn_id and has_tool:
                        with self._lock:
                            st = self._sessions.get(sid)
                            rem = len(evs) - (st["cursor"] if st else 0)
                        if rem > 0 and (rem >= NORMAL_STEP or rem > CATCHUP_THRESHOLD or (st and len(st["entries"]) == 0)):
                            # Small yield so frontend can breathe while backend prefetches the next batch
                            time.sleep(0.15)
                            self.maybe_trigger(sid, items=items, force_wake=True)
