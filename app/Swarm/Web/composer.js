// Floating Liquid Glass composer: contenteditable="plaintext-only" for iOS
// image-only paste menu support, drag-and-drop, canvas compression (1600px JPEG),
// IME-safe Enter/Shift+Enter/Cmd+Enter, and HomeView engine/model controls.
"use strict";

(function () {
  const MAX_ATTACHMENTS = 8;
  const MAX_FILE_BYTES = 8 * 1024 * 1024;
  const MAX_IMAGE_EDGE = 1600;
  const JPEG_QUALITY = 0.8;
  const PNG_TRANSPARENT_LIMIT = 1_200_000;

  const esc = (s) => window.SwarmMarkdown.escapeHtml(s);
  // Material Symbols by name, drawn with the bundled font's ligatures; unknown names draw `build`.
  const sym = (name, size = 18) => {
    const known = !window.SWARM_ICONS || window.SWARM_ICONS.has(name);
    return `<span class="sym" style="--sym-size:${size}px" aria-hidden="true">${esc(name && known ? name : "build")}</span>`;
  };
  // System SF Symbols delivered as @3x alpha-mask PNGs from UIImage(systemName:) in native builds,
  // with Apple-proportioned SVG mask fallbacks in standalone Playwright previews.
  const sfIcon = (name, size = 17) => {
    const key = String(name || "").replace(/[^a-z0-9]+/gi, "-");
    return `<span class="sf-icon" data-sf="${esc(name)}" style="--sf-size:${size}px;--sf-mask:var(--sf-mask-${key})" aria-hidden="true"></span>`;
  };

  function prettyModel(id) {
    if (!id) return "Model";
    const parts = String(id).split("-").map((p) => p ? p[0].toUpperCase() + p.slice(1) : "");
    const last = parts[parts.length - 1];
    if (parts.length > 1 && ["Low", "Medium", "High", "Xhigh", "Minimal"].includes(last)) {
      parts.pop();
      return parts.join(" ") + ` (${last === "Xhigh" ? "XHigh" : last})`;
    }
    return parts.join(" ");
  }

  // agy names one model per effort ("Gemini 4 Neon (High)", id gemini-4-neon-high).
  // The composer shows a model and its effort as two choices.
  const EFFORTS = [
    { key: "minimal", label: "Minimal" },
    { key: "low", label: "Low" },
    { key: "medium", label: "Medium" },
    { key: "high", label: "High" },
    { key: "xhigh", label: "Extra" },
  ];
  const EFFORT_RANK = Object.fromEntries(EFFORTS.map((e, i) => [e.key, i]));
  const effortLabel = (key) => (EFFORTS[EFFORT_RANK[key]] || {}).label || "";

  function splitModel(m) {
    const name = m.name || m.label || prettyModel(m.id);
    const named = /^(.*\S)\s*\((minimal|low|medium|high|xhigh)\)$/i.exec(name);
    if (named) return { family: named[1], effort: named[2].toLowerCase() };
    const suffix = /-(minimal|low|medium|high|xhigh)$/i.exec(m.id || "");
    if (suffix) return { family: name.replace(new RegExp(`\\s*${suffix[1]}$`, "i"), ""), effort: suffix[1].toLowerCase() };
    return { family: name, effort: null };
  }

  /** [{name, variants: [{effort, id}]}] in agy's order; variants low to high, effort null for a model without one. */
  function groupModels(models) {
    const families = [];
    const byName = new Map();
    for (const m of models || []) {
      if (!m || !m.id) continue;
      const { family, effort } = splitModel(m);
      let f = byName.get(family);
      if (!f) {
        f = { name: family, variants: [] };
        byName.set(family, f);
        families.push(f);
      }
      f.variants.push({ effort, id: m.id });
    }
    for (const f of families) {
      f.variants.sort((a, b) => (EFFORT_RANK[a.effort] ?? -1) - (EFFORT_RANK[b.effort] ?? -1));
    }
    return families;
  }

  /** The variant of a family closest to the effort in use (ties go to the higher effort). */
  function closestVariant(family, effort) {
    if (effort == null) return family.variants[family.variants.length - 1];
    const want = EFFORT_RANK[effort] ?? EFFORT_RANK.medium;
    let best = family.variants[0];
    for (const v of family.variants) {
      const d = Math.abs((EFFORT_RANK[v.effort] ?? want) - want);
      const bd = Math.abs((EFFORT_RANK[best.effort] ?? want) - want);
      if (d < bd || (d === bd && (EFFORT_RANK[v.effort] ?? 0) > (EFFORT_RANK[best.effort] ?? 0))) best = v;
    }
    return best;
  }

  function readAsDataURL(blob) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result || ""));
      reader.onerror = () => reject(reader.error || new Error("Read failed"));
      reader.readAsDataURL(blob);
    });
  }

  function loadImage(url) {
    return new Promise((resolve, reject) => {
      const img = new Image();
      img.onload = () => resolve(img);
      img.onerror = () => reject(new Error("Image decode failed"));
      img.src = url;
    });
  }

  function hasAlphaChannel(ctx, w, h) {
    try {
      const data = ctx.getImageData(0, 0, w, h).data;
      const step = Math.max(4, Math.floor(data.length / 4096) * 4);
      for (let i = 3; i < data.length; i += step) {
        if (data[i] < 250) return true;
      }
    } catch (_) {
      return false;
    }
    return false;
  }

  async function compressImageFile(file, fallbackIndex) {
    const objectUrl = URL.createObjectURL(file);
    try {
      const img = await loadImage(objectUrl);
      const w = img.naturalWidth || img.width;
      const h = img.naturalHeight || img.height;
      const scale = Math.min(1, MAX_IMAGE_EDGE / Math.max(w, h, 1));
      const tw = Math.max(1, Math.round(w * scale));
      const th = Math.max(1, Math.round(h * scale));

      const canvas = document.createElement("canvas");
      canvas.width = tw;
      canvas.height = th;
      const ctx = canvas.getContext("2d");
      ctx.drawImage(img, 0, 0, tw, th);

      const isPng = (file.type || "").toLowerCase() === "image/png";
      let outMime = "image/jpeg";
      let dataUrl = "";

      if (isPng && hasAlphaChannel(ctx, tw, th)) {
        const pngUrl = canvas.toDataURL("image/png");
        const approxBytes = Math.floor((pngUrl.length - pngUrl.indexOf(",") - 1) * 0.75);
        if (approxBytes <= PNG_TRANSPARENT_LIMIT) {
          outMime = "image/png";
          dataUrl = pngUrl;
        }
      }

      if (!dataUrl) {
        // Fill white behind transparent regions before JPEG encoding
        if (isPng) {
          ctx.globalCompositeOperation = "destination-over";
          ctx.fillStyle = "#ffffff";
          ctx.fillRect(0, 0, tw, th);
          ctx.globalCompositeOperation = "source-over";
        }
        dataUrl = canvas.toDataURL("image/jpeg", JPEG_QUALITY);
      }

      const comma = dataUrl.indexOf(",");
      const dataBase64 = comma >= 0 ? dataUrl.slice(comma + 1) : "";
      const ext = outMime === "image/png" ? "png" : "jpg";
      const baseName = (file.name || `image-${fallbackIndex}`).replace(/\.[^.]+$/, "");
      return {
        localId: `att-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
        name: `${baseName}.${ext}`,
        mime: outMime,
        dataBase64,
        previewUrl: dataUrl,
        isImage: true,
        size: Math.floor(dataBase64.length * 0.75),
      };
    } finally {
      URL.revokeObjectURL(objectUrl);
    }
  }

  async function processFile(file, idx) {
    const mime = (file.type || "").toLowerCase();
    if (mime.startsWith("image/")) {
      return compressImageFile(file, idx);
    }
    if (file.size > MAX_FILE_BYTES) {
      throw new Error(`"${file.name || "File"}" exceeds 8 MB`);
    }
    const dataUrl = await readAsDataURL(file);
    const comma = dataUrl.indexOf(",");
    const dataBase64 = comma >= 0 ? dataUrl.slice(comma + 1) : "";
    return {
      localId: `att-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
      name: file.name || `file-${idx}`,
      mime: file.type || "application/octet-stream",
      dataBase64,
      previewUrl: null,
      isImage: false,
      size: file.size,
    };
  }

  function normalizeQuoteText(raw) {
    const lines = String(raw || "").replace(/\r\n?/g, "\n").split("\n");
    while (lines.length && lines[0].trim() === "") lines.shift();
    while (lines.length && lines[lines.length - 1].trim() === "") lines.pop();
    const joined = lines.join("\n").trim();
    return joined.length > 4000 ? joined.slice(0, 4000) : joined;
  }

  // Reply puts "> " lines in the draft with the caret on the line under them, as in mail. The message
  // is sent exactly as typed: no blank line is added after the quote.
  function quoteLines(raw) {
    const clean = normalizeQuoteText(raw);
    return clean ? clean.split("\n").map((line) => (line.length ? `> ${line}` : ">")).join("\n") : "";
  }

  // "Send Audio as Attachment": the agent gets the original recordings with the message, after the
  // transcript, in a block the transcript view strips (app.js stripVoiceRecording).
  function appendVoiceRecordings(text, paths) {
    if (!paths.length) return text;
    const block = "<voice-recording>\n" +
      "The message above is a voice transcript and may contain recognition errors. Original recording:\n" +
      paths.join("\n") + "\n" +
      "If any part of the transcript is unclear or doesn't make sense, read the audio to check. Don't mention the audio or the transcript in your reply.\n" +
      "</voice-recording>";
    return text ? `${text}\n\n${block}` : block;
  }

  const CJK_TAIL_RE = /[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]$/;
  const CJK_HEAD_RE = /^[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]/;
  const NO_SPACE_AFTER_RE = /[\s(\[{"'“‘（【《「『]$/;
  const NO_SPACE_BEFORE_RE = /^[\s.,!?;:)\]}"'”’）】》」』、。！？，；：]/;

  function needsSpaceBetween(left, right) {
    if (!left || !right) return false;
    if (NO_SPACE_AFTER_RE.test(left) || NO_SPACE_BEFORE_RE.test(right)) return false;
    if (CJK_TAIL_RE.test(left) || CJK_HEAD_RE.test(right)) return false;
    return true;
  }

  function insertVoiceText(before, after, voice) {
    const b = String(before || "");
    const a = String(after || "");
    const v = String(voice || "").trim();
    if (!v) return { text: b + a, caret: b.length };
    const leftGap = needsSpaceBetween(b, v) ? " " : "";
    const rightGap = needsSpaceBetween(v, a) ? " " : "";
    const head = b + leftGap + v;
    return { text: head + rightGap + a, caret: head.length };
  }

  function joinDraftAndVoice(pre, voice) {
    return insertVoiceText(pre, "", voice).text;
  }

  function splitVoicePreview(text, utterances) {
    const raw = String(text || "");
    if (!raw) return { confirmed: "", pending: "" };
    if (Array.isArray(utterances) && utterances.length) {
      let confirmed = "";
      let pending = "";
      for (const u of utterances) {
        if (!u || typeof u.text !== "string") continue;
        if (u.definite) confirmed += u.text;
        else pending += u.text;
      }
      if (confirmed || pending) return { confirmed, pending };
    }
    const match = raw.match(/^([\s\S]*[。！？.!?\n])\s*([^\n]*)$/);
    if (match) return { confirmed: match[1] + (match[2] ? " " : ""), pending: match[2] };
    return { confirmed: "", pending: raw };
  }

  const VOICE_WAVE_BARS = 24;
  const VOICE_HOLD_MS = 280;
  const VOICE_ARM_GLOW_MS = 85;
  const VOICE_MOVE_SLOP = 12;
  const VOICE_HYSTERESIS = 14;
  const VOICE_OUT_TOP_PAD = 22;
  const VOICE_OUT_SIDE_PAD = 26;
  const VOICE_CENTER_BIAS = 26;
  const VOICE_WAVE_WEIGHTS = Array.from({ length: VOICE_WAVE_BARS }, (_, i) => {
    const norm = (i - (VOICE_WAVE_BARS - 1) / 2) / ((VOICE_WAVE_BARS - 1) / 2);
    return 0.42 + 0.58 * Math.cos(norm * Math.PI * 0.48);
  });

  // Clock-driven damped spring (4 ms substeps, same math as press.js) for magnetic hold targets.
  class VoiceSpring {
    constructor(value, response = 0.24, damping = 0.74) {
      this.value = value;
      this.target = value;
      this.velocity = 0;
      this.k = Math.pow((2 * Math.PI) / response, 2);
      this.c = (4 * Math.PI * damping) / response;
    }
    step(dt) {
      this.velocity += (-this.k * (this.value - this.target) - this.c * this.velocity) * dt;
      this.value += this.velocity * dt;
    }
    snap(value) {
      this.value = value;
      this.target = value;
      this.velocity = 0;
    }
    get settled() {
      return Math.abs(this.value - this.target) < 1e-3 && Math.abs(this.velocity) < 1e-2;
    }
  }

  function createComposer(opts) {
    const dock = opts.dock;
    const slot = opts.slot || dock;
    const mask = opts.mask || null;
    const dropRing = opts.dropRing;
    const post = opts.post;
    // Stop goes through the page, which shows it on the button and the reasoning card at once.
    const stop = opts.onStop || (() => post({ action: "stop", sessionId: state.sessionId }));
    const isNative = Boolean(opts.isNative);
    const getPlatform = opts.getPlatform;
    const hasHardwareKeyboard = opts.hasHardwareKeyboard || (() => getPlatform() === "mac");
    const getLastUserText = opts.getLastUserText;
    const getSafeTop = opts.getSafeTop || (() => 0);
    const onHeightChange = opts.onHeightChange;
    const fetchJSON = opts.fetchJSON || ((path) => fetch(path).then((r) => (r.ok ? r.json() : null)));

    let state = {
      screen: "none", // "chat" | "home" | "none"
      sessionId: null,
      placeholder: "Reply",
      working: false,
      sending: false,
      readOnly: false,
      readOnlyText: "",
      model: null,
      models: [],
      // Home-only
      homeMode: "chat",
      // The new chat's engines ([{mode, name, models, model}]).
      engines: [],
      // A chat's engine, used for the model picker icon.
      engine: "",
      members: [],
      error: null,
    };

    // The browser's floating picker: null, or { kind: "model", page: "root" | <mode> }.
    let picker = null;
    let pickerDir = 0; // 1 pushing a page, -1 going back: the page slides in from that side

    let attachments = [];
    let openMenu = null; // "plus" | null
    let errorText = null;
    let errorClearTimer = null;
    let draftTimer = null;
    let dragDepth = 0;

    // The / and @ menus. Commands and skills come from agy itself (the runner relays its
    // available_commands_update); agents are every agent on the board, ranked by the app (`Mentions.swift`).
    let complete = null; // { kind: "slash" | "mention", node, start, query, items, index }
    let completeSeq = 0;
    let completeDismissed = null; // "kind:start:node" of a menu closed with Escape
    let commandCache = { key: null, at: 0, list: [] };
    let voiceRecordings = []; // WAV paths of the voice inputs in this draft (Send Audio as Attachment)
    let voiceDrafts = []; // recordings kept on the device without text yet: [{id, seconds, state}]
    let mentions = []; // [{ tag: "@滑动引用", id: "swipe-quote" }] agents picked into the draft

    // Voice input: tap mic for hands-free recording, or press-and-hold composer for three-way magnetic snap.
    const voice = {
      phase: "idle", // "idle" | "recording" | "finalizing"
      interaction: "tap", // "tap" | "hold"
      zone: "send", // "stop" | "send" | "cancel"
      finishMode: "send", // "send" | "stop"
      preDraft: "",
      preBefore: "",
      preAfter: "",
      text: "",
      utterances: [],
      levels: new Array(VOICE_WAVE_BARS).fill(0.08),
      anchorRect: null,
      pointerX: null,
      pointerY: null,
      holdPointer: null,
      suppressClickUntil: 0,
    };
    const voiceSprings = {
      stopScale: new VoiceSpring(1),
      stopX: new VoiceSpring(0, 0.2, 0.78),
      stopY: new VoiceSpring(0, 0.2, 0.78),
      sendScale: new VoiceSpring(1),
      sendX: new VoiceSpring(0, 0.2, 0.78),
      sendY: new VoiceSpring(0, 0.2, 0.78),
      cancelScale: new VoiceSpring(0.84),
      cancelX: new VoiceSpring(0, 0.2, 0.76),
      cancelY: new VoiceSpring(12),
    };
    let voiceSpringFrame = 0;
    let voiceSpringLast = 0;
    let lastVoiceMetricsKey = "";
    let voiceMetricsRaf = 0;
    let voiceEnabled = true;

    // Persistent input node so typing / IME composition is never interrupted
    let inputEl = null;
    let savedSelection = null; // { start, end, text } remembered while editing, for touch taps on .voice-btn
    let pendingVoiceCaret = null; // { offset, text } from voice stop while field stays unfocused (app-bugs#187)
    let pendingFocusTap = null; // { x, y, at, hadSaved, savedEnd } captured on unfocused tap into inputEl
    let lastInputPointerDownAt = 0;
    let composing = false;
    let compositionEndedAt = 0;
    let killBuffer = "";
    let lastWasKill = false;
    // Last markup written to each chrome element, so unchanged state is never rewritten
    const written = new WeakMap();

    function setHTML(el, html) {
      if (written.get(el) === html) return;
      written.set(el, html);
      el.innerHTML = html;
    }

    // macOS / iPadOS hardware keyboard Cocoa text bindings (Emacs-style Control keys),
    // which WebKit does not apply to contenteditable on its own.
    function emacsBinding(e) {
      if (!e.ctrlKey || e.metaKey || e.altKey || !hasHardwareKeyboard()) return false;
      const k = (e.code && /^Key[A-Z]$/.test(e.code)) ? e.code.slice(3).toLowerCase() : String(e.key || "").toLowerCase();
      const sel = window.getSelection();
      if (!sel || !sel.rangeCount) return false;
      const alter = e.shiftKey ? "extend" : "move";
      const moves = {
        a: ["backward", "paragraphboundary"],
        e: ["forward", "paragraphboundary"],
        b: ["backward", "character"],
        f: ["forward", "character"],
        p: ["backward", "line"],
        n: ["forward", "line"],
      };
      if (moves[k]) {
        sel.modify(alter, moves[k][0], moves[k][1]);
        return true;
      }
      if (e.shiftKey) return false;
      switch (k) {
        case "d":
          document.execCommand("forwardDelete");
          return true;
        case "h":
          document.execCommand("delete");
          return true;
        case "k": {
          if (sel.isCollapsed) sel.modify("extend", "forward", "paragraphboundary");
          if (sel.isCollapsed) sel.modify("extend", "forward", "character");
          const text = sel.toString();
          if (!text) return true;
          killBuffer = lastWasKill ? (killBuffer + text) : text;
          lastWasKill = true;
          document.execCommand("delete");
          return true;
        }
        case "y":
          if (killBuffer) document.execCommand("insertText", false, killBuffer);
          return true;
        case "o":
          document.execCommand("insertText", false, "\n");
          sel.modify("move", "backward", "character");
          return true;
        case "t": {
          if (!sel.isCollapsed) return true;
          sel.modify("extend", "backward", "character");
          const before = sel.toString();
          sel.collapseToEnd();
          sel.modify("extend", "forward", "character");
          let after = sel.toString();
          if (!after || after === "\n") {
            // At the end of a line: swap the two characters before the caret
            sel.collapseToStart();
            sel.modify("extend", "backward", "character");
            sel.modify("extend", "backward", "character");
            const two = sel.toString();
            if (two.length === 2 && !two.includes("\n")) document.execCommand("insertText", false, two[1] + two[0]);
            return true;
          }
          if (!before || before === "\n") { sel.collapseToEnd(); return true; }
          sel.collapseToEnd();
          sel.modify("extend", "backward", "character");
          sel.modify("extend", "backward", "character");
          document.execCommand("insertText", false, after + before);
          return true;
        }
        default:
          return false;
      }
    }

    // Fast, zero-layout DOM text walker for contenteditable="plaintext-only": avoids reading
    // innerText, which forces a synchronous style+layout flush on every keystroke.
    function readInputText(el) {
      if (!el) return "";
      const kids = el.childNodes;
      const len = kids.length;
      if (len === 0) return "";
      if (len === 1) {
        const first = kids[0];
        if (first.nodeType === 3) return first.data;
        if (first.nodeName === "BR") return "";
      }
      let out = "";
      let lineStart = true;
      function walk(node, isRoot) {
        const children = node.childNodes;
        for (let i = 0; i < children.length; i += 1) {
          const child = children[i];
          if (child.nodeType === 3) {
            if (child.data) {
              out += child.data;
              lineStart = child.data.endsWith("\n");
            }
          } else if (child.nodeType === 1) {
            const tag = child.nodeName;
            if (tag === "BR") {
              if (!isRoot && children.length === 1) continue;
              if (isRoot && i === children.length - 1 && (lineStart || i === 0)) continue;
              out += "\n";
              lineStart = true;
            } else if (tag === "DIV" || tag === "P" || tag === "LI") {
              if (!lineStart) {
                out += "\n";
                lineStart = true;
              }
              const beforeLen = out.length;
              walk(child, false);
              if (i < children.length - 1 && (out.length === beforeLen || !lineStart)) {
                out += "\n";
                lineStart = true;
              }
            } else {
              walk(child, false);
            }
          }
        }
      }
      walk(el, true);
      return out;
    }

    function getText() {
      if (!inputEl) return "";
      let t = readInputText(inputEl);
      // WebKit leaves a single trailing newline in empty contenteditable
      if (t === "\n") t = "";
      // The zero-width space after a quote holds the empty line the caret sits on (insertQuote).
      return t.replace(/\r\n?/g, "\n").replace(/\u200b/g, "");
    }

    function offsetInInput(targetNode, targetOffset) {
      if (!inputEl) return 0;
      let out = 0;
      let lineStart = true;
      let found = false;
      const countText = (s) => s.replace(/\r\n?/g, "\n").replace(/\u200b/g, "").length;
      function walk(node, isRoot) {
        if (found) return;
        const children = node.childNodes;
        const atContainer = node === targetNode;
        for (let i = 0; i < children.length; i += 1) {
          if (atContainer && i === targetOffset) { found = true; return; }
          const child = children[i];
          if (child.nodeType === 3) {
            if (child === targetNode) {
              out += countText(child.data.slice(0, Math.min(targetOffset, child.data.length)));
              found = true;
              return;
            }
            if (child.data) {
              out += countText(child.data);
              lineStart = child.data.endsWith("\n");
            }
          } else if (child.nodeType === 1) {
            const tag = child.nodeName;
            if (tag === "BR") {
              if (!isRoot && children.length === 1) continue;
              if (isRoot && i === children.length - 1 && (lineStart || i === 0)) continue;
              out += 1;
              lineStart = true;
            } else if (tag === "DIV" || tag === "P" || tag === "LI") {
              if (!lineStart) {
                out += 1;
                lineStart = true;
              }
              const beforeLen = out;
              walk(child, false);
              if (found) return;
              if (i < children.length - 1 && (out === beforeLen || !lineStart)) {
                out += 1;
                lineStart = true;
              }
            } else {
              walk(child, false);
              if (found) return;
            }
          }
        }
        if (atContainer && targetOffset >= children.length) {
          found = true;
        }
      }
      walk(inputEl, true);
      return out;
    }

    function getInputSelectionRange() {
      if (!inputEl || document.activeElement !== inputEl) return null;
      const sel = window.getSelection();
      if (!sel || sel.rangeCount === 0) return null;
      const range = sel.getRangeAt(0);
      if (!inputEl.contains(range.startContainer) || !inputEl.contains(range.endContainer)) return null;
      const len = getText().length;
      const start = Math.max(0, Math.min(len, offsetInInput(range.startContainer, range.startOffset)));
      const end = Math.max(start, Math.min(len, offsetInInput(range.endContainer, range.endOffset)));
      return { start, end };
    }

    function rememberInputSelection() {
      if (!inputEl || voice.phase !== "idle" || document.activeElement !== inputEl) return;
      const range = getInputSelectionRange();
      if (range) savedSelection = { start: range.start, end: range.end, text: getText() };
    }

    // The dock's height follows the text in the same task: a transcript that fills the field right
    // after the voice bar went away would otherwise leave --dock-height at the shorter panel until the
    // next frame (it hung below the window's foot in between).
    function clearDanglingInputSelection() {
      if (!inputEl) return;
      const sel = window.getSelection();
      if (!sel || sel.rangeCount === 0) return;
      const range = sel.getRangeAt(0);
      if (inputEl.contains(range.startContainer) || inputEl.contains(range.endContainer)) {
        sel.removeAllRanges();
      }
    }

    function setText(value) {
      if (!inputEl) return;
      savedSelection = null;
      pendingVoiceCaret = null;
      if (document.activeElement !== inputEl) clearDanglingInputSelection();
      inputEl.textContent = value || "";
      syncActionButton();
      syncHeight(true);
    }

    function setInputCaret(offset) {
      if (!inputEl) return;
      const sel = window.getSelection();
      if (!sel) return;
      const text = getText();
      const range = document.createRange();
      const target = (typeof offset === "number") ? Math.max(0, Math.min(text.length, offset)) : text.length;
      if (target >= text.length) {
        if (inputEl.lastChild && inputEl.lastChild.nodeType === 3) {
          range.setStart(inputEl.lastChild, inputEl.lastChild.data.length);
          range.collapse(true);
        } else {
          range.selectNodeContents(inputEl);
          range.collapse(false);
        }
      } else {
        let remaining = target;
        let placed = false;
        function walk(node) {
          if (placed) return;
          if (node.nodeType === 3) {
            const len = node.data.length;
            if (remaining <= len) {
              range.setStart(node, remaining);
              range.collapse(true);
              placed = true;
              return;
            }
            remaining -= len;
            return;
          }
          if (node.nodeName === "BR") {
            if (remaining === 0) {
              const parent = node.parentNode;
              const idx = parent ? Array.prototype.indexOf.call(parent.childNodes, node) : 0;
              if (parent) {
                range.setStart(parent, idx);
                range.collapse(true);
                placed = true;
                return;
              }
            }
            remaining -= 1;
            return;
          }
          for (let i = 0; i < node.childNodes.length && !placed; i += 1) {
            walk(node.childNodes[i]);
          }
        }
        walk(inputEl);
        if (!placed) {
          range.selectNodeContents(inputEl);
          range.collapse(false);
        }
      }
      sel.removeAllRanges();
      sel.addRange(range);
    }

    function caretOffsetFromPoint(x, y) {
      if (!inputEl) return null;
      let node = null;
      let off = 0;
      if (typeof document.caretRangeFromPoint === "function") {
        const r = document.caretRangeFromPoint(x, y);
        if (r) { node = r.startContainer; off = r.startOffset; }
      } else if (typeof document.caretPositionFromPoint === "function") {
        const pos = document.caretPositionFromPoint(x, y);
        if (pos) { node = pos.offsetNode; off = pos.offset; }
      }
      if (!node || !inputEl.contains(node)) return null;
      const len = getText().length;
      return Math.max(0, Math.min(len, offsetInInput(node, off)));
    }

    // iOS WKWebView often collapses the first caret to offset 0 when tapping an unfocused
    // contenteditable="plaintext-only" whose text was just replaced programmatically (e.g. voice stop,
    // app-bugs#187). Correct trailing-space taps to text end and broken offset-0 placements using the
    // rendered text rects, while keeping deliberate mid-word and left-edge taps intact.
    function correctCaretOnFocusFromTap(tap, clickPt) {
      if (!inputEl || document.activeElement !== inputEl || voice.phase !== "idle") return;
      const text = getText();
      if (!text.length) return;
      const sel = getInputSelectionRange();
      if (sel && sel.start !== sel.end) return;

      const pt = (clickPt && (clickPt.x || clickPt.y)) ? clickPt
        : (tap && (tap.x || tap.y) ? { x: tap.x, y: tap.y } : null);

      if (pt) {
        const contentRange = document.createRange();
        contentRange.selectNodeContents(inputEl);
        const rects = Array.from(contentRange.getClientRects()).filter((r) => r.width > 0 || r.height > 0);
        const firstRect = rects[0] || null;
        const lastRect = rects.length ? rects[rects.length - 1] : null;
        const tapBelowLast = Boolean(lastRect && pt.y > lastRect.bottom + 2);
        const tapRightOfLast = Boolean(lastRect && pt.y >= lastRect.top - 4 && pt.x > lastRect.right + 2);
        if (tapBelowLast || tapRightOfLast) {
          setInputCaret(text.length);
          pendingVoiceCaret = null;
          return;
        }
        const atZero = !sel || (sel.start === 0 && sel.end === 0);
        const clearlyPastFirstChar = Boolean(firstRect && (pt.x > firstRect.left + 12 || pt.y > firstRect.bottom + 4));
        if (atZero && clearlyPastFirstChar) {
          const hit = caretOffsetFromPoint(pt.x, pt.y);
          if (hit !== null && hit > 0) {
            setInputCaret(hit);
          } else {
            const fallback = (tap && tap.hadSaved && typeof tap.savedEnd === "number")
              ? tap.savedEnd
              : text.length;
            setInputCaret(fallback);
          }
          pendingVoiceCaret = null;
          return;
        }
        if (sel && sel.start > 0) {
          pendingVoiceCaret = null;
        }
        return;
      }

      if (pendingVoiceCaret && pendingVoiceCaret.text === text) {
        setInputCaret(pendingVoiceCaret.offset);
        pendingVoiceCaret = null;
      }
    }

    // The composer is fixed and always in view: nothing to scroll to. WebKit ignores
    // preventScroll on a contenteditable inside position:fixed and jumps window.scrollY
    // (and occasionally scrollX) toward the fixed rect's viewport coordinate (0 on iOS/iPadOS,
    // rect.centerY - innerHeight/2 on Mac). Restore the scroll position synchronously before paint.
    function focusInput(caret) {
      if (!inputEl) return;
      const sx = window.scrollX;
      const sy = window.scrollY;
      voice.suppressClickUntil = 0;
      inputEl.focus({ preventScroll: true });
      if (caret !== false) {
        setInputCaret(typeof caret === "number" ? caret : null);
      }
      if (window.scrollX !== sx || window.scrollY !== sy) {
        window.scrollTo(sx, sy);
      }
    }

    function focus() {
      focusInput(true);
    }

    function canSendNow() {
      if (attachments.length > 0) return true;
      return getText().trim().length > 0;
    }

    function showError(msg, autoClearMs = 0) {
      clearTimeout(errorClearTimer);
      errorClearTimer = null;
      errorText = msg || null;
      renderError();
      if (errorText && autoClearMs > 0) {
        errorClearTimer = setTimeout(() => {
          errorClearTimer = null;
          if (errorText === msg) {
            errorText = null;
            renderError();
          }
        }, autoClearMs);
      }
    }

    function renderError() {
      const el = dock.querySelector(".composer-error");
      const text = errorText || (state.screen === "home" ? state.error : null);
      if (!el) return;
      if (text) {
        el.textContent = text;
        el.hidden = false;
      } else {
        el.textContent = "";
        el.hidden = true;
      }
    }

    function scheduleDraftSync() {
      if (state.screen !== "chat" && state.screen !== "home") return;
      if (state.screen === "chat" && !state.sessionId) return;
      clearTimeout(draftTimer);
      const screen = state.screen;
      const sid = screen === "home" ? "" : state.sessionId;
      draftTimer = setTimeout(() => {
        draftTimer = null;
        if (state.screen === screen && (screen === "home" || state.sessionId === sid)) {
          post({ action: "draftChanged", sessionId: sid, text: getText() });
        }
      }, 150);
    }

    function clearDraft() {
      clearTimeout(draftTimer);
      draftTimer = null;
      lastWasKill = false;
      state.sending = false;
      voiceRecordings = [];
      setText("");
      attachments = [];
      errorText = null;
      renderAttachments();
      renderError();
      syncActionButton();
    }

    function submit(mode) {
      if (state.readOnly || state.sending) return;
      const rawText = expandMentions(getText().trim());
      if (!rawText && attachments.length === 0) return;
      closeComplete();
      mentions = [];
      const text = appendVoiceRecordings(
        rawText, voiceRecordings);
      voiceRecordings = [];
      const payloadAtts = attachments.map((a) => {
        const out = { name: a.name, mime: a.mime };
        if (a.id) out.id = a.id;
        if (a.dataBase64) out.dataBase64 = a.dataBase64;
        return out;
      });
      const sendMode = mode === "queue" ? "queue" : "steer";

      if (state.screen === "home") {
        state.sending = true;
        errorText = null;
        renderError();
        syncActionButton();
        post({
          action: "createSession",
          mode: state.homeMode,
          model: state.model || undefined,
          text,
          attachments: payloadAtts,
        });
        return;
      }

      if (state.screen === "chat") {
        const sid = state.sessionId;
        post({
          action: "send",
          sessionId: sid,
          text,
          mode: sendMode,
          attachments: payloadAtts,
        });
        clearDraft();
        if (sid) post({ action: "draftChanged", sessionId: sid, text: "" });
      }
    }

    async function addFiles(fileList) {
      const files = Array.from(fileList || []);
      if (!files.length) return;
      showError(null);

      for (let i = 0; i < files.length; i += 1) {
        if (attachments.length >= MAX_ATTACHMENTS) {
          showError(`Up to ${MAX_ATTACHMENTS} attachments per message`);
          break;
        }
        try {
          const item = await processFile(files[i], attachments.length + 1);
          attachments.push(item);
        } catch (err) {
          showError(err && err.message ? err.message : "Could not attach file");
        }
      }
      renderAttachments();
      syncActionButton();
    }

    function appendNativeAttachments(list) {
      if (!Array.isArray(list) || !list.length) return;
      showError(null);
      for (const a of list) {
        if (attachments.length >= MAX_ATTACHMENTS) {
          showError(`Up to ${MAX_ATTACHMENTS} attachments per message`);
          break;
        }
        attachments.push({
          localId: a.id || `native-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
          id: a.id,
          name: a.name || "attachment",
          mime: a.mime || "application/octet-stream",
          previewUrl: a.previewUrl || null,
          isImage: Boolean(a.isImage || (a.mime && a.mime.startsWith("image/"))),
          size: a.size || 0,
        });
      }
      renderAttachments();
      syncActionButton();
    }

    function renderAttachments() {
      const strip = dock.querySelector(".att-strip");
      if (!strip) return;
      if (!attachments.length) {
        strip.innerHTML = "";
        strip.hidden = true;
        return;
      }
      strip.hidden = false;
      strip.innerHTML = attachments.map((a, idx) => {
        if (a.isImage && a.previewUrl) {
          return `<div class="att-thumb" data-att-idx="${idx}">` +
            `<button class="att-thumb-btn" type="button" data-att-preview="${idx}" aria-label="${esc(a.name)}">` +
            `<img src="${esc(a.previewUrl)}" alt="${esc(a.name)}"></button>` +
            `<button class="att-remove" type="button" data-att-remove="${idx}" aria-label="Remove ${esc(a.name)}">${sym("close", 13)}</button>` +
            `</div>`;
        }
        return `<div class="att-file" data-att-idx="${idx}">` +
          `${sym("attach_file", 16)}` +
          `<span class="att-file-name">${esc(a.name)}</span>` +
          `<button class="att-remove" type="button" data-att-remove="${idx}" aria-label="Remove ${esc(a.name)}">${sym("close", 14)}</button>` +
          `</div>`;
      }).join("");
    }

    let lastActionBtn = null;
    let lastActionKey = "";
    function syncActionButton() {
      const actionsEl = dock.querySelector(".composer-actions");
      const voiceBtn = dock.querySelector(".voice-btn");
      const btn = dock.querySelector(".send-btn");
      if (!btn) return;
      let kind, cls, disabled, label, html, sendHidden, voiceHidden;
      const voiceDisabled = Boolean(state.sending) || !voiceEnabled;
      if (state.sending) {
        kind = "sending";
        cls = "send-btn ready";
        disabled = true;
        sendHidden = false;
        voiceHidden = true;
        label = "Sending";
        html = `<span class="spinner sm" style="--spin-color:#ffffff"></span>`;
      } else {
        const ready = canSendNow();
        if (ready) {
          kind = "send";
          cls = "send-btn ready";
          disabled = false;
          sendHidden = false;
          voiceHidden = true;
          label = "Send";
          html = sfIcon("arrow.up", 15);
        } else if (state.screen === "chat" && state.working) {
          kind = "stop";
          cls = "send-btn stop";
          disabled = Boolean(state.stopping);
          sendHidden = false;
          voiceHidden = !voiceEnabled;
          label = state.stopping ? "Stopping" : "Stop";
          html = state.stopping ? `<span class="spinner sm" style="--spin-color:var(--paper)"></span>` : sfIcon("stop.fill", 11);
        } else {
          kind = "send";
          cls = "send-btn";
          disabled = true;
          sendHidden = true;
          voiceHidden = !voiceEnabled;
          label = "Send";
          html = sfIcon("arrow.up", 15);
        }
      }
      if (voiceBtn) {
        if (voiceBtn.hidden !== voiceHidden) voiceBtn.hidden = voiceHidden;
        if (voiceBtn.disabled !== voiceDisabled) voiceBtn.disabled = voiceDisabled;
      }
      if (actionsEl) {
        const actionsHidden = Boolean(sendHidden && voiceHidden);
        if (actionsEl.hidden !== actionsHidden) actionsEl.hidden = actionsHidden;
      }
      const key = `${kind}|${cls}|${disabled ? 1 : 0}|${sendHidden ? 1 : 0}|${voiceHidden ? 1 : 0}|${label}`;
      if (btn === lastActionBtn && key === lastActionKey) return;
      lastActionBtn = btn;
      lastActionKey = key;
      btn.className = cls;
      btn.hidden = sendHidden;
      btn.disabled = disabled;
      btn.dataset.kind = kind;
      btn.setAttribute("aria-label", label);
      btn.innerHTML = html;
      scheduleVoiceMetrics();
    }

    function positionMenu(menu) {
      if (!menu || menu.hidden) return;
      const vv = window.visualViewport;
      const vw = vv ? vv.width : window.innerWidth;
      const vh = vv ? vv.height : window.innerHeight;
      const pad = 8;

      menu.style.transform = "";
      const anchor = menu.parentElement;
      const anchorTop = anchor ? anchor.getBoundingClientRect().top : vh;
      const availH = Math.max(120, Math.floor(anchorTop - getSafeTop() - 16));
      menu.style.maxHeight = `${Math.min(260, availH)}px`;

      const r = menu.getBoundingClientRect();
      let dx = 0;
      if (r.right > vw - pad) dx = (vw - pad) - r.right;
      if (r.left + dx < pad) dx = pad - r.left;
      if (dx) menu.style.transform = `translateX(${Math.round(dx)}px)`;
    }

    // In the app the + and folder menus are the system's own (UIMenu, an NSMenu on the Mac): the page
    // hands native the rows of its hidden pop-menu and where the button is, and native answers with
    // menuPick and the row's index, which clicks that row here. A plain browser keeps the web menu.
    const nativeMenus = Boolean(window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.swarm);

    function menuRows(name) {
      const menu = dock.querySelector(`.pop-menu[data-menu="${name}"]`);
      return menu ? Array.from(menu.querySelectorAll(".pop-item")) : [];
    }

    function currentModelSubtitle() {
      if (!state.models || !state.models.length) return "";
      const choice = currentChoice();
      const fam = shortFamily(choice.family.name);
      const eff = choice.variant && choice.variant.effort ? effortLabel(choice.variant.effort) : "";
      return eff ? `${fam} ${eff}` : fam;
    }

    function openNativeMenu(name) {
      const btn = dock.querySelector(`[data-menu-toggle="${name}"]`);
      if (!btn) return;
      const r = btn.getBoundingClientRect();
      if (name === "plus") {
        const items = [
          { id: "pick:photos", title: "Photos", icon: "photo" },
          { id: "pick:files", title: "Files", icon: "paperclip" },
        ];
        if (state.models && state.models.length > 0) {
          items.push({
            inline: true,
            title: "",
            children: [{
              title: "Model",
              subtitle: currentModelSubtitle() || undefined,
              icon: isClaudeMode(currentEngineMode()) ? "asterisk" : "sparkle",
              children: nativePickerItems("model"),
            }],
          });
        }
        post({
          action: "menu",
          menu: name,
          rect: { x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height) },
          items,
        });
        return;
      }
      const items = menuRows(name).map((b, index) => ({
        index,
        title: (b.querySelector(".pop-item-label")?.textContent || "").trim(),
        subtitle: (b.querySelector(".pop-item-value")?.textContent || "").trim() || undefined,
        icon: b.dataset.sf || undefined,
        checked: b.classList.contains("selected") || undefined,
        hidden: b.hidden,
      })).filter((i) => !i.hidden && i.title);
      if (!items.length) return;
      post({
        action: "menu",
        menu: name,
        rect: { x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height) },
        items,
      });
    }

    function pickMenu(name, index, id) {
      if (id === "pick:photos") { post({ action: "pickPhotos" }); return; }
      if (id === "pick:files") { post({ action: "pickFiles" }); return; }
      if (name === "picker" || (typeof id === "string" && id.startsWith("["))) return pickNativePicker(id);
      const row = menuRows(name)[index];
      if (row) row.click();
    }

    // In the app the model and location pickers are the system's menu, like +: engine, then effort
    // and model; device, then folder.
    function nativePickerItems(kind) {
      const modelRows = (models, selected, mode) => {
        const families = groupModels(models);
        let family = null;
        let variant = null;
        for (const f of families) {
          const v = f.variants.find((x) => x.id === selected);
          if (v) { family = f; variant = v; }
        }
        const rows = [];
        if (variant && family.variants.length > 1) {
          rows.push({ inline: true, title: "", children: family.variants.map((v) => ({
            id: JSON.stringify(["model", mode, v.id]), title: effortLabel(v.effort) || "Default", checked: v.id === selected,
          })) });
        }
        rows.push({ inline: true, title: "", children: families.map((f) => ({
          id: JSON.stringify(["family", mode, f.name]), title: f.name, checked: f === family,
        })) });
        return rows;
      };
      if (kind !== "model") return [];
      if (state.screen !== "home") return modelRows(state.models, state.model, currentEngineMode());
      const engines = enginesList();
      if (engines.length === 1) return modelRows(state.models, state.model, state.homeMode);
      return engines.map((e) => {
        const current = e.mode === state.homeMode;
        const selected = current ? state.model : null;
        return {
          title: e.name,
          subtitle: current ? (modelLabel(state.models, state.model) || undefined) : undefined,
          icon: isClaudeMode(e.mode) ? "asterisk" : "sparkle",
          children: modelRows(current ? state.models : e.models, selected, e.mode),
        };
      });
    }

    function openNativePicker(kind) {
      const anchor = dock.querySelector(`[data-picker='${kind}']:not([hidden])`) || dock.querySelector(".plus-btn");
      if (!anchor) return;
      const r = anchor.getBoundingClientRect();
      post({
        action: "menu",
        menu: "picker",
        rect: { x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height) },
        items: nativePickerItems(kind),
      });
    }

    function pickNativePicker(id) {
      let pick;
      try { pick = JSON.parse(id); } catch { return; }
      if (!Array.isArray(pick)) return;
      const [what, mode, value] = pick;
      if (what === "model") return pickModelFrom(mode, value);
      if (what === "family") {
        const e = state.screen === "home" ? enginesList().find((x) => x.mode === mode) : null;
        const models = e && mode !== state.homeMode ? e.models : state.models;
        const current = state.screen !== "home" || mode === state.homeMode ? state.model : (e && e.model);
        pickModelFrom(mode, familyVariant(models, value, current));
      }
    }

    function setOpenMenu(name) {
      openMenu = openMenu === name ? null : name;
      dock.querySelectorAll(".pop-menu").forEach((m) => {
        const show = m.dataset.menu === openMenu;
        m.hidden = !show;
        if (show) positionMenu(m);
        else m.style.transform = "";
      });
      scheduleVoiceMetrics();
    }

    function currentChoice() {
      const families = groupModels(state.models);
      for (const f of families) {
        const v = f.variants.find((x) => x.id === state.model);
        if (v) return { families, family: f, variant: v };
      }
      const { family, effort } = splitModel({ id: state.model || "" });
      return { families, family: { name: state.model ? family : "Model", variants: [] }, variant: { effort, id: state.model } };
    }

    function pickModel(id) {
      if (!id || id === state.model) return;
      state.model = id;
      renderMenusAndChrome();
      post({ action: "setModel", sessionId: state.sessionId || undefined, model: id });
    }

    function repositionMenus() {
      if (openMenu) {
        const active = dock.querySelector(`.pop-menu[data-menu="${openMenu}"]`);
        if (active && !active.hidden) positionMenu(active);
      }
    }

    // ---- Toolbar chip and its picker ----

    const isPhone = () => document.documentElement.dataset.phone === "1";

    // The toolbar names a model without its maker and generation: "Gemini 4 Neon" is "Neon",
    // "Sonnet 5.5" is "Sonnet".
    function shortFamily(name) {
      const short = String(name || "").replace(/^(Gemini|Claude)\s+(\d+(\.\d+)?\s+)?/i, "").replace(/\s+\d+(\.\d+)?$/, "");
      return short || name;
    }

    function isClaudeMode(mode) {
      return mode === "claude" || /^claude-/i.test(mode || "");
    }

    function engineIcon(mode) {
      return sfIcon(isClaudeMode(mode) ? "asterisk" : "sparkle", 15);
    }

    function currentEngineMode() {
      if (state.screen === "home") return state.homeMode;
      return /claude/i.test(state.engine || "") ? "claude" : "chat";
    }

    const chipMain = (icon, label) => `${icon}<span class="chip-label">${esc(label)}</span>`;

    function renderChips() {
      const row = dock.querySelector("[data-slot='model-menu-row']");
      if (!row) return;
      const hasModels = state.models && state.models.length > 0;
      row.hidden = !hasModels;
      if (hasModels) {
        const iconSlot = row.querySelector("[data-slot='model-menu-icon']");
        const valSlot = row.querySelector("[data-slot='model-menu-val']");
        if (iconSlot) setHTML(iconSlot, engineIcon(currentEngineMode()));
        if (valSlot) valSlot.textContent = currentModelSubtitle();
      }
    }

    function pickerRow({ attrs = "", icon = "", title, value = "", checked = false, nav = false }) {
      return `<button class="picker-row" type="button" ${attrs}>` +
        (icon ? `<span class="picker-icon">${icon}</span>` : "") +
        `<span class="picker-title">${esc(title)}</span>` +
        (value ? `<span class="picker-value">${esc(value)}</span>` : "") +
        (checked ? `<span class="picker-check">${sfIcon("checkmark", 16)}</span>` : "") +
        (nav ? `<span class="picker-chev">${sfIcon("chevron.right", 12)}</span>` : "") +
        `</button>`;
    }

    function enginesList() {
      if (state.engines && state.engines.length) return state.engines;
      return [{ mode: state.homeMode, name: isClaudeMode(state.homeMode) ? "Claude Code" : "Antigravity", models: state.models, model: state.model }];
    }

    function modelLabel(models, id) {
      for (const f of groupModels(models)) {
        const v = f.variants.find((x) => x.id === id);
        if (v) return f.name + (v.effort ? ` ${effortLabel(v.effort)}` : "");
      }
      return "";
    }

    // The page for one engine's models: families with a check, then the effort as a segmented control.
    function modelPage(models, selected, mode) {
      const families = groupModels(models);
      let family = families[0];
      let variant = null;
      for (const f of families) {
        const v = f.variants.find((x) => x.id === selected);
        if (v) { family = f; variant = v; }
      }
      const rows = families.map((f) => pickerRow({
        attrs: `data-pick-family="${esc(f.name)}" data-engine="${esc(mode)}"`,
        title: f.name,
        checked: Boolean(variant) && f === family,
      })).join("");
      let effort = "";
      if (variant && family.variants.length > 1) {
        effort = `<div class="picker-seg" role="radiogroup" aria-label="Effort">` +
          family.variants.map((v) => `<button type="button" role="radio" class="${v.id === selected ? "on" : ""}" aria-checked="${v.id === selected}" data-pick-model="${esc(v.id)}" data-engine="${esc(mode)}">${esc(effortLabel(v.effort) || "Default")}</button>`).join("") +
          `</div>`;
      }
      // The effort first: the families end the page, inside the panel's bottom corners.
      return `${effort}<div class="picker-group">${rows}</div>`;
    }

    function pickerPage() {
      if (!picker || picker.kind !== "model") return null;
      if (state.screen !== "home") {
        return { title: state.engine || "Model", back: false, body: modelPage(state.models, state.model, currentEngineMode()) };
      }
      if (picker.page === "root") {
        const rows = enginesList().map((e) => pickerRow({
          attrs: `data-picker-page="${esc(e.mode)}"`,
          icon: engineIcon(e.mode),
          title: e.name,
          value: e.mode === state.homeMode ? modelLabel(state.models, state.model) : modelLabel(e.models, e.model),
          checked: false,
          nav: true,
        })).join("");
        return { title: "Model", back: false, body: `<div class="picker-group">${rows}</div>` };
      }
      const e = enginesList().find((x) => x.mode === picker.page) || enginesList()[0];
      const selected = e.mode === state.homeMode ? state.model : null;
      return { title: e.name, back: true, body: modelPage(e.models, selected, e.mode) };
    }

    // A plain browser has no system menu: the same two levels float above the chip as a glass menu,
    // closed by a tap outside. In the app every platform opens the system's menu (openNativePicker).
    function renderPicker() {
      const pop = dock.querySelector("[data-slot='picker-pop']");
      if (!pop) return;
      const page = pickerPage();
      if (!page) {
        if (!pop.hidden) { pop.hidden = true; setHTML(pop, ""); }
        return;
      }
      pop.hidden = false;
      const body = `<div class="picker-body${pickerDir ? (pickerDir > 0 ? " push" : " pop") : ""}">${page.body}</div>`;
      const nav = page.back
        ? `<div class="picker-nav"><button class="picker-btn" type="button" data-picker-back="1" aria-label="Back">${sfIcon("chevron.left", 15)}</button>` +
          `<div class="picker-name">${esc(page.title)}</div><span class="picker-btn-space"></span></div>`
        : "";
      const anchor = dock.querySelector(".plus-btn");
      const row = dock.querySelector(".composer-row");
      if (anchor && row) pop.style.left = `${Math.max(0, anchor.getBoundingClientRect().left - row.getBoundingClientRect().left)}px`;
      setHTML(pop, nav + body);
      pickerDir = 0;
    }

    function openPicker(kind) {
      if (kind !== "model") return;
      if (nativeMenus) return openNativePicker(kind);
      setOpenMenu(null);
      if (picker && picker.kind === kind) return closePicker();
      picker = { kind, page: "root" };
      if (state.screen === "home" && enginesList().length === 1) picker.page = enginesList()[0].mode;
      renderChips();
      renderPicker();
      scheduleVoiceMetrics();
    }

    function closePicker() {
      if (!picker) return;
      picker = null;
      renderChips();
      renderPicker();
      scheduleVoiceMetrics();
    }

    function pickModelFrom(mode, id) {
      if (!id) return;
      if (state.screen === "home" && mode && mode !== state.homeMode) {
        const e = enginesList().find((x) => x.mode === mode);
        state.homeMode = mode;
        if (e) state.models = e.models;
        post({ action: "setMode", mode });
        state.model = null;
      }
      pickModel(id);
      renderPicker();
    }

    // Keeps the effort when switching family: the nearest one, ties going up.
    function familyVariant(models, name, currentId) {
      const f = groupModels(models).find((x) => x.name === name);
      if (!f || !f.variants.length) return null;
      let cur = null;
      for (const g of groupModels(models)) {
        const v = g.variants.find((x) => x.id === currentId);
        if (v) cur = v.effort;
      }
      if (!cur) return (f.variants.find((v) => v.effort === "high") || f.variants[f.variants.length - 1]).id;
      const rank = EFFORT_RANK[cur] ?? 0;
      let best = f.variants[0];
      let bestD = Infinity;
      for (const v of f.variants) {
        const d = (EFFORT_RANK[v.effort] ?? 0) - rank;
        const ad = Math.abs(d) + (d < 0 ? 0.1 : 0);
        if (ad < bestD) { bestD = ad; best = v; }
      }
      return best.id;
    }

    // A tap on +, the waveform, or send must not take focus or clear the selection from the field.
    dock.addEventListener("mousedown", (e) => { if (e.target.closest(".plus-btn, .voice-btn")) e.preventDefault(); });
    document.addEventListener("selectionchange", () => {
      rememberInputSelection();
      scheduleVoiceMetrics();
    });

    // The other members of this swarm as the draft names them: "@<name the app shows>", which goes
    // out as "@<id>" (the user knows the names, not the ids). Longest first, so one name that starts
    // another never takes its place.
    function memberTags() {
      return (state.members || [])
        .filter((m) => m.name && m.conversation && m.conversation !== state.sessionId)
        .map((m) => ({ tag: `@${m.label || m.name}`, id: m.name }))
        .sort((a, b) => b.tag.length - a.tag.length);
    }
    const tagEnds = (text, at) => at === text.length || /[\s,，.。:：;；!?！？)）]/.test(text[at]);
    function memberTagAt(text, i, tags) {
      if (text[i] !== "@" || (i > 0 && !/\s/.test(text[i - 1]))) return null;
      return (tags || memberTags()).find((t) => text.startsWith(t.tag, i) && tagEnds(text, i + t.tag.length)) || null;
    }

    function renderMenusAndChrome() {
      renderChips();
      renderPicker();

      if (inputEl) {
        const ph = "Ask anything";
        if (inputEl.getAttribute("data-placeholder") !== ph) {
          inputEl.setAttribute("data-placeholder", ph);
          // WebKit can keep drawing the old attr() text in ::before after the attribute changes
          // (a worker's "Message <name>" stayed after switching chats): flipping a class that a
          // rule names makes it restyle the pseudo-element.
          inputEl.classList.toggle("ph-flip");
        }
      }

      syncActionButton();
      renderError();
    }

    // ---- / and @ menus ----

    function caretContext() {
      // The text node holding the caret and the caret's offset in it, plus all text before the caret.
      const sel = window.getSelection();
      if (!inputEl || !sel || !sel.rangeCount || !sel.isCollapsed) return null;
      const node = sel.anchorNode;
      if (!node || node.nodeType !== 3 || !inputEl.contains(node)) return null;
      const range = document.createRange();
      range.selectNodeContents(inputEl);
      range.setEnd(node, sel.anchorOffset);
      return { node, offset: sel.anchorOffset, before: range.toString() };
    }

    function findToken() {
      const ctx = caretContext();
      if (!ctx) return null;
      const local = ctx.node.data.slice(0, ctx.offset);
      // A slash command only as the message's first word, as in agy.
      const slash = /^\/([^\s/]*)$/.exec(ctx.before.replace(/^\s+/, ""));
      if (slash) {
        return { kind: "slash", node: ctx.node, start: ctx.offset - slash[1].length - 1, end: ctx.offset, query: slash[1] };
      }
      const at = /(^|\s)@([^\s@]*)$/.exec(local);
      if (at) {
        return { kind: "mention", node: ctx.node, start: ctx.offset - at[2].length - 1, end: ctx.offset, query: at[2] };
      }
      return null;
    }

    function completeScope() {
      if (state.screen === "chat" && state.sessionId) return `session=${encodeURIComponent(state.sessionId)}`;
      return "";
    }

    function updateComplete() {
      if (!inputEl || state.readOnly || state.screen === "none" || voice.phase !== "idle") return closeComplete();
      const tok = findToken();
      if (!tok) {
        completeDismissed = null;
        return closeComplete();
      }
      const id = `${tok.kind}:${tok.start}`;
      if (completeDismissed && completeDismissed.id === id && completeDismissed.node === tok.node) return closeComplete();
      completeDismissed = null;
      const prevIndex = complete && complete.kind === tok.kind && complete.query === tok.query ? complete.index : 0;
      complete = Object.assign({}, complete && complete.kind === tok.kind ? { items: complete.items } : { items: [] }, tok, { index: prevIndex });
      const seq = ++completeSeq;
      if (tok.kind === "slash") {
        loadCommands().then((list) => {
          if (seq !== completeSeq || !complete) return;
          complete.items = rankCommands(list, tok.query);
          complete.index = Math.min(complete.index, Math.max(0, complete.items.length - 1));
          renderComplete();
        });
        return;
      }
      // Every agent on the board, ranked by the app.
      const session = state.screen === "chat" && state.sessionId ? state.sessionId : "";
      fetchJSON(`/v1/complete/agents?session=${encodeURIComponent(session)}&q=${encodeURIComponent(tok.query)}`)
        .then((res) => {
          if (seq !== completeSeq || !complete) return;
          complete.items = ((res && res.items) || []).map((it) => Object.assign({ kind: "agent" }, it));
          complete.index = Math.min(complete.index, Math.max(0, complete.items.length - 1));
          renderComplete();
        })
        .catch(() => {});
    }

    function loadCommands() {
      const key = completeScope();
      if (commandCache.key === key && performance.now() - commandCache.at < 60000) {
        return Promise.resolve(commandCache.list);
      }
      return fetchJSON(`/v1/complete/commands${key ? "?" + key : ""}`)
        .then((res) => {
          const list = (res && res.commands) || [];
          commandCache = { key, at: performance.now(), list };
          return list;
        })
        .catch(() => commandCache.list || []);
    }

    function rankCommands(list, query) {
      const q = (query || "").toLowerCase();
      if (!q) return list.map((c) => Object.assign({ kind: "command" }, c));
      const scored = [];
      for (const c of list) {
        const n = c.name.toLowerCase();
        let score = null;
        if (n === q) score = 0;
        else if (n.startsWith(q)) score = 1;
        else if (n.split(/[-_:]/).some((w) => w.startsWith(q))) score = 2;
        else if (q.length >= 2 && n.includes(q)) score = 3;
        else if (q.length >= 3 && (c.description || "").toLowerCase().includes(q)) score = 4;
        if (score !== null) scored.push([score, c]);
      }
      scored.sort((a, b) => a[0] - b[0]);
      return scored.map(([, c]) => Object.assign({ kind: "command" }, c));
    }

    function renderComplete() {
      const menu = dock.querySelector("[data-slot='complete']");
      if (!menu) return;
      const items = complete ? complete.items : [];
      if (!complete || !items.length) {
        if (!menu.hidden) {
          menu.hidden = true;
          setHTML(menu, "");
        }
        return;
      }
      const html = items.map((it, i) => {
        let title;
        let detail;
        if (it.kind === "command") {
          title = `/${it.name}`;
          detail = it.description || "";
        } else {
          title = it.label || it.name;
          detail = it.detail || "";
        }
        return `<div class="complete-item${i === complete.index ? " active" : ""}" role="option" data-complete-idx="${i}"` +
          ` aria-selected="${i === complete.index ? "true" : "false"}">` +
          `<span class="complete-icon">${it.kind === "agent" && window.Bloub ? window.Bloub.svg({ conversation: it.session, name: it.name, shape: it.shape, face: it.face, color: it.color }, 20) : sym("bolt", 17)}</span>` +
          `<span class="complete-title">${esc(title)}</span>` +
          (detail ? `<span class="complete-detail">${esc(detail)}</span>` : "") +
          `</div>`;
      }).join("");
      menu.hidden = false;
      setHTML(menu, html);
      const active = menu.querySelector(".complete-item.active");
      if (active && typeof active.scrollIntoView === "function") active.scrollIntoView({ block: "nearest" });
    }

    function closeComplete() {
      completeSeq += 1;
      if (!complete) return;
      complete = null;
      renderComplete();
    }

    function dismissComplete() {
      if (complete) completeDismissed = { id: `${complete.kind}:${complete.start}`, node: complete.node };
      closeComplete();
    }

    function completeKey(e) {
      const items = complete.items || [];
      const ctrl = e.ctrlKey && !e.metaKey && !e.altKey;
      const k = String(e.key || "");
      if (k === "Escape") {
        dismissComplete();
        return true;
      }
      if (!items.length) return false;
      if (k === "ArrowDown" || (ctrl && k.toLowerCase() === "n")) {
        complete.index = (complete.index + 1) % items.length;
        renderComplete();
        return true;
      }
      if (k === "ArrowUp" || (ctrl && k.toLowerCase() === "p")) {
        complete.index = (complete.index - 1 + items.length) % items.length;
        renderComplete();
        return true;
      }
      if ((k === "Enter" && !e.shiftKey && !e.altKey && !e.metaKey) || (k === "Tab" && !e.shiftKey)) {
        pickComplete(complete.index);
        return true;
      }
      return false;
    }

    function pickComplete(index) {
      if (!complete || !inputEl) return;
      const it = complete.items[index];
      const tok = complete;
      if (!it || !tok.node || !inputEl.contains(tok.node)) return closeComplete();
      let insert;
      if (it.kind === "command") insert = `/${it.name} `;
      else {
        const tag = `@${it.label || it.name}`;
        mentions = mentions.filter((m) => m.tag !== tag).concat([{ tag, id: it.name }]);
        post({ action: "mentioned", name: it.name, session: it.session || "" });
        insert = `${tag} `;
      }
      const node = tok.node;
      const end = Math.min(node.data.length, Math.max(tok.end, tok.start));
      node.data = node.data.slice(0, tok.start) + insert + node.data.slice(end);
      const sel = window.getSelection();
      if (sel) {
        const range = document.createRange();
        range.setStart(node, tok.start + insert.length);
        range.collapse(true);
        sel.removeAllRanges();
        sel.addRange(range);
      }
      completeDismissed = null;
      closeComplete();
      focusInput(false);
      syncActionButton();
      scheduleDraftSync();
      syncHeight(true);
    }

    function expandMentions(text) {
      // "@<name the app shows>" of a member or of an agent picked from the menu goes out as "@<its id>",
      // which the runner links to that agent. A hand-typed "@id" stays as it is.
      if (!text) return text;
      const seen = new Set();
      const tags = memberTags().concat(mentions).filter((t) => !seen.has(t.tag) && seen.add(t.tag))
        .sort((a, b) => b.tag.length - a.tag.length);
      if (!tags.length) return text;
      let out = "";
      let i = 0;
      while (i < text.length) {
        const hit = memberTagAt(text, i, tags);
        if (hit) {
          out += `@${hit.id}`;
          i += hit.tag.length;
        } else {
          out += text[i];
          i += 1;
        }
      }
      return out;
    }

    function ensureScaffold() {
      if (state.screen === "none") {
        dock.hidden = true;
        observeComposerBody();
        return;
      }
      dock.hidden = false;

      if (state.readOnly) {
        inputEl = null;
        lastActionBtn = null;
        lastActionKey = "";
        slot.innerHTML = `<div class="composer-inner"><div class="readonly-pill glass">${esc(state.readOnlyText || "Read only: from the Antigravity app")}</div></div>`;
        observeComposerBody();
        return;
      }

      if (inputEl && slot.contains(inputEl)) {
        renderMenusAndChrome();
        observeComposerBody();
        return;
      }

      const waveBarsHtml = Array.from({ length: VOICE_WAVE_BARS }, () => `<span class="voice-wave-bar"></span>`).join("");
      slot.innerHTML = `
        <div class="composer-inner">
          <div class="composer-error" hidden></div>
          <div class="composer-voice-drafts" hidden></div>
          <div class="voice-cancel-float glass" aria-hidden="true" hidden>${sfIcon("xmark", 15)}</div>
          <div class="composer-row">
            <div class="menu-anchor plus-anchor">
              <button class="plus-btn glass" type="button" data-menu-toggle="plus" aria-label="Add photos or files">${sfIcon("plus", 20)}</button>
              <div class="pop-menu" data-menu="plus" hidden>
                <button class="pop-item" type="button" data-pick="photos" data-sf="photo">${sym("image", 18)}<span class="pop-item-label">Photos</span></button>
                <button class="pop-item" type="button" data-pick="files" data-sf="paperclip">${sym("attach_file", 18)}<span class="pop-item-label">Files</span></button>
                <button class="pop-item" type="button" data-picker="model" data-slot="model-menu-row" hidden><span class="pop-item-icon" data-slot="model-menu-icon">${sfIcon("sparkle", 15)}</span><span class="pop-item-label">Model</span><span class="pop-item-value" data-slot="model-menu-val"></span><span class="picker-chev">${sfIcon("chevron.right", 12)}</span></button>
              </div>
            </div>
            <div class="composer-box glass">
              <div class="voice-zone-wash" aria-hidden="true"></div>
              <div class="att-strip" hidden></div>
              <div class="composer-voice-preview" hidden></div>
              <div class="composer-bar">
                <div class="composer-input" contenteditable="plaintext-only" role="textbox" aria-multiline="true" spellcheck="false" autocorrect="off" data-placeholder="Ask anything"></div>
                <div class="composer-actions">
                  <button class="voice-btn" type="button" aria-label="Voice input">${sfIcon("waveform", 20)}</button>
                  <button class="send-btn" type="button" data-kind="send" aria-label="Send" hidden disabled>${sfIcon("arrow.up", 15)}</button>
                </div>
              </div>
              <div class="composer-voice-bar" hidden>
                <button class="voice-slot voice-cancel" type="button" data-voice-action="cancel" aria-label="Cancel voice input">${sfIcon("xmark", 15)}</button>
                <div class="voice-center">
                  <div class="voice-wave" aria-hidden="true">${waveBarsHtml}</div>
                </div>
                <button class="voice-slot voice-stop" type="button" data-voice-action="stop" aria-label="Stop recording">${sfIcon("stop.fill", 11)}</button>
                <button class="voice-slot voice-send" type="button" data-voice-action="send" aria-label="Stop and send">${sfIcon("arrow.up", 15)}</button>
              </div>
            </div>
            <div class="complete-menu" data-slot="complete" role="listbox" hidden></div>
            <div class="picker-pop glass" data-slot="picker-pop" hidden></div>
          </div>
        </div>`;

      inputEl = slot.querySelector(".composer-input");
      lastActionBtn = null;
      lastActionKey = "";
      bindInputEvents();
      renderAttachments();
      renderMenusAndChrome();
      renderVoiceUI();
      renderVoiceDrafts();
      observeComposerBody();
      scheduleVoiceMetrics();
    }

    function bindInputEvents() {
      if (!inputEl) return;

      inputEl.addEventListener("compositionstart", () => { composing = true; });
      inputEl.addEventListener("compositionend", () => {
        composing = false;
        compositionEndedAt = performance.now();
      });

      inputEl.addEventListener("input", () => {
        pendingVoiceCaret = null;
        pendingFocusTap = null;
        if (!composing && inputEl.childNodes.length === 1 && inputEl.firstChild.nodeName === "BR") inputEl.textContent = "";
        if (!composing && voiceRecordings.length && !inputEl.textContent.trim()) voiceRecordings = [];
        if (errorText) showError(null);
        syncActionButton();
        scheduleDraftSync();
        if (!composing) updateComplete();
        scheduleVoiceMetrics();
        });
      inputEl.addEventListener("compositionend", () => setTimeout(updateComplete, 0));
      inputEl.addEventListener("keyup", (e) => {
        if (e.key === "ArrowLeft" || e.key === "ArrowRight" || e.key === "Home" || e.key === "End") updateComplete();
      });
      inputEl.addEventListener("click", (e) => {
        updateComplete();
        if (pendingFocusTap && performance.now() - pendingFocusTap.at < 800) {
          const tap = pendingFocusTap;
          pendingFocusTap = null;
          const clickPt = (e.clientX || e.clientY) ? { x: e.clientX, y: e.clientY } : null;
          correctCaretOnFocusFromTap(tap, clickPt);
          requestAnimationFrame(() => correctCaretOnFocusFromTap(tap, clickPt));
        } else if (pendingVoiceCaret) {
          pendingVoiceCaret = null;
        }
      });
      inputEl.addEventListener("focus", () => {
        if (voice.phase !== "idle") {
          inputEl.blur();
          return;
        }
        const now = performance.now();
        if (voice.suppressClickUntil && now < voice.suppressClickUntil && lastInputPointerDownAt < voice.suppressClickUntil - 400) {
          inputEl.blur();
          return;
        }
        scheduleVoiceMetrics();
        const tap = (pendingFocusTap && now - pendingFocusTap.at < 800) ? pendingFocusTap : null;
        correctCaretOnFocusFromTap(tap, null);
        requestAnimationFrame(() => correctCaretOnFocusFromTap(tap, null));
      });
      inputEl.addEventListener("blur", () => {
        // Clear any collapsed caret still anchored inside the now-unfocused contenteditable so
        // iOS WKWebView does not leave a stray or block-tall UIStandardTextCursorView (app-bugs#199).
        const sel = window.getSelection();
        if (sel && sel.rangeCount > 0 && sel.isCollapsed) {
          clearDanglingInputSelection();
        }
        scheduleVoiceMetrics();
        setTimeout(() => {
          if (!inputEl || document.activeElement !== inputEl) closeComplete();
        }, 120);
      });

      const recordFocusTapDown = (e) => {
        lastWasKill = false;
        const now = performance.now();
        lastInputPointerDownAt = now;
        if (document.activeElement !== inputEl && voice.phase === "idle") {
          if (pendingFocusTap && now - pendingFocusTap.at < 80) return;
          const text = getText();
          const saved = (pendingVoiceCaret && pendingVoiceCaret.text === text)
            ? pendingVoiceCaret.offset
            : (savedSelection && savedSelection.text === text ? savedSelection.end : null);
          pendingFocusTap = {
            x: e.clientX,
            y: e.clientY,
            at: now,
            hadSaved: saved !== null,
            savedEnd: saved,
          };
        }
      };
      inputEl.addEventListener("pointerdown", recordFocusTapDown);
      inputEl.addEventListener("mousedown", recordFocusTapDown);

      inputEl.addEventListener("keydown", (e) => {
        // Strict Chinese / Japanese / Korean IME composition guard
        // WebKit can deliver the Return or Escape that commits/cancels a candidate after compositionend.
        if (e.isComposing || composing || e.keyCode === 229 || e.which === 229) return;
        if ((e.key === "Enter" || e.key === "Escape") && performance.now() - compositionEndedAt < 80) return;
        if (voice.phase !== "idle") return;

        const modOnly = e.key === "Control" || e.key === "Shift" || e.key === "Alt" || e.key === "Meta";
        const keyChar = (e.code && /^Key[A-Z]$/.test(e.code)) ? e.code.slice(3).toLowerCase() : String(e.key || "").toLowerCase();
        const isCtrlK = e.ctrlKey && !e.metaKey && !e.altKey && !e.shiftKey && keyChar === "k";
        if (!modOnly && !isCtrlK) lastWasKill = false;

        if (complete && completeKey(e)) {
          e.preventDefault();
          return;
        }

        if (emacsBinding(e)) {
          e.preventDefault();
          return;
        }

        if (e.key === "Enter") {
          if (e.shiftKey || e.altKey) {
            // Shift+Enter / Option+Enter always inserts a newline, never submits
            return;
          }
          if (e.metaKey) {
            e.preventDefault();
            submit("queue");
            return;
          }
          // Plain Enter: steer on Mac or when a hardware keyboard is attached; newline on touch soft keyboard
          if (!e.ctrlKey && hasHardwareKeyboard()) {
            e.preventDefault();
            submit("steer");
            return;
          }
          return;
        }

        if (e.key === "ArrowUp" && !getText() && attachments.length === 0) {
          const prev = getLastUserText && getLastUserText();
          if (prev) {
            e.preventDefault();
            setText(prev);
            focus();
          }
          return;
        }
      });

      inputEl.addEventListener("paste", (e) => {
        lastWasKill = false;
        const dt = e.clipboardData;
        if (!dt) return;
        const files = [];
        if (dt.items && dt.items.length) {
          for (const item of dt.items) {
            if (item.kind === "file") {
              const f = item.getAsFile();
              if (f) files.push(f);
            }
          }
        } else if (dt.files && dt.files.length) {
          for (const f of dt.files) files.push(f);
        }
        if (files.length > 0) {
          e.preventDefault();
          addFiles(files);
        }
      });
    }

    // A pick from the / or @ menu keeps the keyboard up and the caret where it was.
    const completeDown = (e) => {
      const row = e.target.closest && e.target.closest("[data-complete-idx]");
      if (!row) return;
      e.preventDefault();
      if (e.type === "pointerdown" && complete) {
        complete.index = Number(row.dataset.completeIdx) || 0;
        renderComplete();
      }
    };
    dock.addEventListener("mousedown", completeDown);
    dock.addEventListener("pointerdown", completeDown);
    dock.addEventListener("mousemove", (e) => {
      const row = e.target.closest && e.target.closest("[data-complete-idx]");
      if (!row || !complete) return;
      const i = Number(row.dataset.completeIdx) || 0;
      if (i !== complete.index) {
        complete.index = i;
        dock.querySelectorAll(".complete-item").forEach((el, j) => el.classList.toggle("active", j === i));
      }
    });

    // Delegated clicks inside composer dock
    dock.addEventListener("click", (e) => {
      const completeRow = e.target.closest("[data-complete-idx]");
      if (completeRow) {
        pickComplete(Number(completeRow.dataset.completeIdx) || 0);
        return;
      }
      const toggle = e.target.closest("[data-menu-toggle]");
      if (toggle) {
        e.stopPropagation();
        if (nativeMenus) openNativeMenu(toggle.dataset.menuToggle);
        else setOpenMenu(toggle.dataset.menuToggle);
        return;
      }

      const pick = e.target.closest("[data-pick]");
      if (pick) {
        setOpenMenu(null);
        post({ action: pick.dataset.pick === "photos" ? "pickPhotos" : "pickFiles" });
        return;
      }

      const chip = e.target.closest("[data-picker]");
      if (chip) {
        if (!chip.disabled) openPicker(chip.dataset.picker);
        return;
      }
      if (e.target.closest("[data-picker-back]")) {
        if (picker) { picker.page = "root"; pickerDir = -1; renderPicker(); }
        return;
      }
      const pageBtn = e.target.closest("[data-picker-page]");
      if (pageBtn && picker) {
        picker.page = pageBtn.dataset.pickerPage;
        pickerDir = 1;
        renderPicker();
        return;
      }
      const famBtn = e.target.closest("[data-pick-family]");
      if (famBtn) {
        const mode = famBtn.dataset.engine;
        const e2 = state.screen === "home" ? enginesList().find((x) => x.mode === mode) : null;
        const models = e2 ? e2.models : state.models;
        const current = state.screen !== "home" || mode === state.homeMode ? state.model : (e2 && e2.model);
        pickModelFrom(mode, familyVariant(models, famBtn.dataset.pickFamily, current));
        return;
      }
      const effBtn = e.target.closest("[data-pick-model]");
      if (effBtn) {
        pickModelFrom(effBtn.dataset.engine, effBtn.dataset.pickModel);
        return;
      }

      const removeAtt = e.target.closest("[data-att-remove]");
      if (removeAtt) {
        const idx = Number(removeAtt.dataset.attRemove);
        if (idx >= 0 && idx < attachments.length) {
          attachments.splice(idx, 1);
          renderAttachments();
          syncActionButton();
        }
        return;
      }

      const previewAtt = e.target.closest("[data-att-preview]");
      if (previewAtt) {
        const idx = Number(previewAtt.dataset.attPreview);
        const imgs = attachments.filter((a) => a.isImage && a.previewUrl);
        const clicked = attachments[idx];
        const imgIdx = Math.max(0, imgs.indexOf(clicked));
        if (imgs.length) {
          post({ action: "previewImage", urls: imgs.map((a) => a.previewUrl), index: imgIdx });
        }
        return;
      }

      const voiceBtn = e.target.closest(".voice-btn");
      if (voiceBtn) {
        if (performance.now() < voice.suppressClickUntil) return;
        if (e.button === 0 && !e.ctrlKey && isVoiceBtnClickValid(voiceBtn, e)) startVoiceClick();
        return;
      }

      const voiceAction = e.target.closest("[data-voice-action]");
      if (voiceAction && !voiceAction.disabled) {
        // Stop raises no on-screen keyboard; with a keyboard attached the cursor goes back to the field.
        voice.editAfter = voiceAction.dataset.voiceAction === "stop" && hasHardwareKeyboard();
        finishVoiceClick(voiceAction.dataset.voiceAction);
        return;
      }
      // A tap on the transcript preview (or wave area while empty) in tap mode stops recording to edit.
      if (voice.phase === "recording" && voice.interaction !== "hold" && e.target.closest(".composer-voice-preview, .voice-center")) {
        voice.editAfter = true;
        finishVoiceClick("stop");
        return;
      }

      const draftAction = e.target.closest("[data-voice-draft]");
      if (draftAction) {
        const row = draftAction.closest(".voice-draft");
        if (row) post({ action: "voiceDraft", id: row.dataset.id, op: draftAction.dataset.voiceDraft });
        return;
      }

      const sendBtn = e.target.closest(".send-btn");
      if (sendBtn && !sendBtn.disabled) {
        if (sendBtn.dataset.kind === "stop") {
          stop();
        } else {
          submit("steer");
        }
      }
    });

    // Close popovers on outside click
    document.addEventListener("click", (e) => {
      if (openMenu && !e.target.closest(".menu-anchor")) setOpenMenu(null);
    });
    document.addEventListener("pointerdown", (e) => {
      if (picker && !dock.contains(e.target)) closePicker();
    }, true);

    // Global paste when window is focused but cursor is not inside input
    document.addEventListener("paste", (e) => {
      if (state.screen === "none" || state.readOnly) return;
      if (inputEl && (e.target === inputEl || inputEl.contains(e.target))) return;
      const dt = e.clipboardData;
      if (!dt) return;
      const files = [];
      if (dt.items) {
        for (const item of dt.items) {
          if (item.kind === "file") {
            const f = item.getAsFile();
            if (f) files.push(f);
          }
        }
      }
      if (files.length > 0) {
        e.preventDefault();
        addFiles(files);
      }
    });

    // Window-wide drag-and-drop
    function hasFiles(e) {
      return e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files");
    }
    function resetDrag() {
      dragDepth = 0;
      dropRing.hidden = true;
    }
    window.addEventListener("dragenter", (e) => {
      if (state.screen === "none" || state.readOnly || !hasFiles(e)) return;
      e.preventDefault();
      dragDepth += 1;
      dropRing.hidden = false;
    });
    window.addEventListener("dragover", (e) => {
      if (state.screen === "none" || state.readOnly || !hasFiles(e)) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = "copy";
    });
    window.addEventListener("dragleave", (e) => {
      if (e.relatedTarget == null) {
        resetDrag();
        return;
      }
      if (dragDepth <= 0) return;
      dragDepth -= 1;
      if (dragDepth === 0) dropRing.hidden = true;
    });
    window.addEventListener("dragend", resetDrag);
    window.addEventListener("blur", resetDrag);
    window.addEventListener("drop", (e) => {
      resetDrag();
      if (state.screen === "none" || state.readOnly) return;
      if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) {
        e.preventDefault();
        addFiles(e.dataTransfer.files);
      }
    });

    // Dynamically track floating dock height and composer-midline bottom mask
    let lastDockHeight = -1;
    let lastMaskHeight = -1;
    let lastMaskFade = -1;
    let observedBodyEl = null;

    function getComposerBody() {
      return slot.querySelector(".composer-box, .readonly-pill");
    }

    function syncMask() {
      if (!mask) return;
      const bodyEl = getComposerBody();
      if (dock.hidden || !bodyEl) {
        mask.hidden = true;
        if (lastMaskHeight !== 0) {
          lastMaskHeight = 0;
          document.documentElement.style.setProperty("--composer-mask-height", "0px");
        }
        if (lastMaskFade !== 0) {
          lastMaskFade = 0;
          document.documentElement.style.setProperty("--composer-mask-fade", "0px");
        }
        return;
      }
      const dockRect = dock.getBoundingClientRect();
      const bodyRect = bodyEl.getBoundingClientRect();
      if (bodyRect.height <= 0 || dockRect.height <= 0) {
        mask.hidden = true;
        return;
      }
      const half = bodyRect.height / 2;
      const midY = bodyRect.top + half;
      const maskHeight = Math.max(0, Number((dockRect.bottom - midY).toFixed(2)));
      const fadeHeight = Math.max(0, Math.min(maskHeight, Number(half.toFixed(2))));
      mask.hidden = maskHeight <= 0;
      if (maskHeight !== lastMaskHeight) {
        lastMaskHeight = maskHeight;
        document.documentElement.style.setProperty("--composer-mask-height", `${maskHeight}px`);
      }
      if (fadeHeight !== lastMaskFade) {
        lastMaskFade = fadeHeight;
        document.documentElement.style.setProperty("--composer-mask-fade", `${fadeHeight}px`);
      }
    }

    // ---- Voice input: tap mic (hands-free) or press-and-hold composer (three-way magnetic snap) ----

    const prefersReducedMotion = () =>
      typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    function hasNonCollapsedInputSelection() {
      if (!inputEl) return false;
      const sel = window.getSelection();
      if (!sel || sel.isCollapsed || sel.rangeCount === 0) return false;
      const range = sel.getRangeAt(0);
      return inputEl.contains(range.startContainer) || inputEl.contains(range.endContainer);
    }

    function canVoiceHoldNow() {
      if (!voiceEnabled) return false;
      if (state.screen !== "chat" && state.screen !== "home") return false;
      if (state.readOnly || state.sending || dock.hidden || openMenu || picker || complete) return false;
      if (voice.phase !== "idle") return false;
      if (!inputEl || !slot.contains(inputEl)) return false;
      if (hasNonCollapsedInputSelection()) return false;
      return true;
    }

    // .composer-dock adds var(--vv-top, 0px) to its CSS `top` (app.css / viewport.js) to counter
    // transient WebKit fixed-box offsets during scroll jumps or focus transitions. Native touches
    // (`UITouch.location(in: webView)`) stay in the visual WKWebView coordinate space without that
    // offset, so strip --vv-top before syncing hit rects or resolving hold zones (app-bugs#215).
    function getVvTop() {
      const root = document.documentElement;
      const raw = root.style.getPropertyValue("--vv-top") || getComputedStyle(root).getPropertyValue("--vv-top");
      const v = parseFloat(raw);
      return Number.isFinite(v) ? v : 0;
    }

    function getViewportHeight() {
      const vpH = parseFloat(document.documentElement.style.getPropertyValue("--vp-h"));
      if (Number.isFinite(vpH) && vpH > 0) return Math.round(vpH);
      return Math.round(window.innerHeight || 0);
    }

    function rectDict(r, yShift) {
      return {
        x: Math.round(r.left),
        y: Math.round(r.top - (yShift || 0)),
        width: Math.max(0, Math.round(r.width)),
        height: Math.max(0, Math.round(r.height)),
      };
    }

    function syncVoiceMetrics(force) {
      const canHold = canVoiceHoldNow();
      let rects = [];
      let excluded = [];
      const vvTop = getVvTop();
      if (canHold && inputEl) {
        const box = slot.querySelector(".composer-box");
        const boxR = box ? box.getBoundingClientRect() : null;
        if (boxR && boxR.width > 0 && boxR.height > 0) {
          // Single-row Messages capsule: the whole capsule stays holdable even with text (non-collapsed
          // selection disables hold in canVoiceHoldNow so native selection handles stay free).
          rects = [rectDict(boxR, vvTop)];
          const skipNodes = [
            slot.querySelector(".plus-btn"),
            box.querySelector(".send-btn"),
          ];
          for (const node of skipNodes) {
            if (!node || node.hidden) continue;
            if (node.classList.contains("send-btn") && node.disabled) continue;
            const nr = node.getBoundingClientRect();
            if (nr.width > 0 && nr.height > 0) excluded.push(rectDict(nr, vvTop));
          }
        }
      }
      const viewportHeight = getViewportHeight();
      const key = `${canHold ? 1 : 0}|${viewportHeight}|${JSON.stringify(rects)}|${JSON.stringify(excluded)}`;
      if (!force && key === lastVoiceMetricsKey) return;
      lastVoiceMetricsKey = key;
      if (isNative) {
        post({ action: "voiceMetrics", canHold, rects, excluded, viewportHeight });
      }
    }

    function scheduleVoiceMetrics() {
      if (!voiceEnabled || !isNative || voiceMetricsRaf) return;
      voiceMetricsRaf = requestAnimationFrame(() => {
        voiceMetricsRaf = 0;
        syncVoiceMetrics(false);
      });
    }

    function currentVoiceBoxRect() {
      const box = slot.querySelector(".composer-box");
      if (box) {
        const r = box.getBoundingClientRect();
        if (r.width > 0 && r.height > 0) {
          const vvTop = getVvTop();
          voice.anchorRect = {
            left: r.left,
            right: r.right,
            top: r.top - vvTop,
            bottom: r.bottom - vvTop,
            width: r.width,
            height: r.height,
          };
        }
      }
      return voice.anchorRect;
    }

    function resolveVoiceZone(x, y, prevZone, isInitial) {
      const r = currentVoiceBoxRect();
      if (!r) return prevZone || "send";
      const splitX = r.left + r.width * 0.5;
      const outTop = r.top - VOICE_OUT_TOP_PAD;
      const outLeft = r.left - VOICE_OUT_SIDE_PAD;
      const outRight = r.right + VOICE_OUT_SIDE_PAD;
      // Bottom edge never cancels so a thumb resting near the phone's bottom safe area does not misfire.
      if (isInitial || !prevZone) {
        if (y < outTop || x < outLeft || x > outRight) return "cancel";
        return x < splitX - VOICE_CENTER_BIAS ? "stop" : "send";
      }
      if (prevZone === "cancel") {
        const backInside = (
          y >= outTop + VOICE_HYSTERESIS &&
          x >= outLeft + VOICE_HYSTERESIS &&
          x <= outRight - VOICE_HYSTERESIS
        );
        if (!backInside) return "cancel";
        return x >= splitX ? "send" : "stop";
      }
      if (y < outTop || x < outLeft || x > outRight) return "cancel";
      if (prevZone === "send") return x < splitX - VOICE_HYSTERESIS ? "stop" : "send";
      if (prevZone === "stop") return x >= splitX + VOICE_HYSTERESIS ? "send" : "stop";
      return x >= splitX ? "send" : "stop";
    }

    function clearHoldTransforms() {
      if (voiceSpringFrame) {
        cancelAnimationFrame(voiceSpringFrame);
        voiceSpringFrame = 0;
      }
      const stopBtn = slot.querySelector(".voice-stop");
      const sendBtn = slot.querySelector(".voice-send");
      const cancelFloat = slot.querySelector(".voice-cancel-float");
      if (stopBtn) stopBtn.style.transform = "";
      if (sendBtn) sendBtn.style.transform = "";
      if (cancelFloat) cancelFloat.style.transform = "";
    }

    function paintHoldSprings() {
      const stopBtn = slot.querySelector(".voice-stop");
      const sendBtn = slot.querySelector(".voice-send");
      const cancelFloat = slot.querySelector(".voice-cancel-float");
      if (stopBtn) {
        stopBtn.style.transform = `translate3d(${voiceSprings.stopX.value.toFixed(1)}px, ${voiceSprings.stopY.value.toFixed(1)}px, 0) scale(${voiceSprings.stopScale.value.toFixed(3)})`;
      }
      if (sendBtn) {
        sendBtn.style.transform = `translate3d(${voiceSprings.sendX.value.toFixed(1)}px, ${voiceSprings.sendY.value.toFixed(1)}px, 0) scale(${voiceSprings.sendScale.value.toFixed(3)})`;
      }
      if (cancelFloat) {
        cancelFloat.style.transform = `translate3d(${voiceSprings.cancelX.value.toFixed(1)}px, ${voiceSprings.cancelY.value.toFixed(1)}px, 0) scale(${voiceSprings.cancelScale.value.toFixed(3)})`;
      }
    }

    function tickVoiceSprings(now) {
      if (voice.phase !== "recording" || voice.interaction !== "hold") {
        clearHoldTransforms();
        return;
      }
      const dt = Math.min(0.25, Math.max(0, (now - voiceSpringLast) / 1000));
      voiceSpringLast = now;
      const steps = Math.max(1, Math.ceil(dt / 0.004));
      const all = Object.values(voiceSprings);
      for (let i = 0; i < steps; i += 1) {
        for (let j = 0; j < all.length; j += 1) all[j].step(dt / steps);
      }
      paintHoldSprings();
      if (all.every((s) => s.settled)) {
        voiceSpringFrame = 0;
        return;
      }
      voiceSpringFrame = requestAnimationFrame(tickVoiceSprings);
    }

    function updateHoldMagneticVisuals() {
      const box = slot.querySelector(".composer-box");
      const voiceBar = slot.querySelector(".composer-voice-bar");
      const cancelFloat = slot.querySelector(".voice-cancel-float");
      if (!box || !voiceBar) return;

      const isHold = voice.phase !== "idle" && voice.interaction === "hold";
      const finalizing = voice.phase === "finalizing";
      const stopBtn = voiceBar.querySelector(".voice-stop");
      const sendBtn = voiceBar.querySelector(".voice-send");

      if (!isHold) {
        if (stopBtn) stopBtn.classList.remove("snapped", "dimmed");
        if (sendBtn) sendBtn.classList.remove("snapped", "dimmed");
        if (cancelFloat) {
          cancelFloat.hidden = true;
          cancelFloat.classList.remove("visible", "engaged");
        }
        clearHoldTransforms();
        return;
      }

      const activeZone = finalizing ? voice.finishMode : voice.zone;
      box.dataset.voiceZone = activeZone;
      if (stopBtn) {
        stopBtn.classList.toggle("snapped", activeZone === "stop");
        stopBtn.classList.toggle("dimmed", activeZone !== "stop");
      }
      if (sendBtn) {
        sendBtn.classList.toggle("snapped", activeZone === "send");
        sendBtn.classList.toggle("dimmed", activeZone !== "send");
      }

      if (finalizing) {
        if (cancelFloat) {
          cancelFloat.hidden = true;
          cancelFloat.classList.remove("visible", "engaged");
        }
        clearHoldTransforms();
        return;
      }

      const r = currentVoiceBoxRect();
      const px = voice.pointerX;
      const py = voice.pointerY;
      const pull = (d, cap) => Math.tanh(d / 95) * cap;
      const nearTop = Boolean(r && py !== null && py < r.top + 8);
      const showCancel = voice.zone === "cancel" || nearTop;

      if (cancelFloat) {
        cancelFloat.hidden = false;
        cancelFloat.classList.toggle("visible", showCancel);
        cancelFloat.classList.toggle("engaged", voice.zone === "cancel");
      }

      voiceSprings.stopScale.target = voice.zone === "stop" ? 1.14 : 0.9;
      voiceSprings.sendScale.target = voice.zone === "send" ? 1.16 : 0.9;
      if (r && px !== null && py !== null) {
        voiceSprings.stopX.target = voice.zone === "stop" ? pull(px - (r.left + 32), 7) : 0;
        voiceSprings.stopY.target = voice.zone === "stop" ? pull(py - (r.bottom - 28), 5) : 0;
        voiceSprings.sendX.target = voice.zone === "send" ? pull(px - (r.right - 32), 7) : 0;
        voiceSprings.sendY.target = voice.zone === "send" ? pull(py - (r.bottom - 28), 5) : 0;
        voiceSprings.cancelX.target = showCancel ? pull(px - (r.left + r.width / 2), 18) : 0;
      } else {
        voiceSprings.stopX.target = 0;
        voiceSprings.stopY.target = 0;
        voiceSprings.sendX.target = 0;
        voiceSprings.sendY.target = 0;
        voiceSprings.cancelX.target = 0;
      }
      voiceSprings.cancelScale.target = voice.zone === "cancel" ? 1.14 : (showCancel ? 0.96 : 0.8);
      voiceSprings.cancelY.target = voice.zone === "cancel" ? -4 : (showCancel ? 4 : 14);

      if (prefersReducedMotion()) {
        for (const s of Object.values(voiceSprings)) s.snap(s.target);
        paintHoldSprings();
        return;
      }
      if (!voiceSpringFrame) {
        voiceSpringLast = performance.now();
        voiceSpringFrame = requestAnimationFrame(tickVoiceSprings);
      }
    }

    function renderVoiceWave() {
      const waveEl = slot.querySelector(".voice-wave");
      if (!waveEl) return;
      const bars = waveEl.children;
      const isFinalizing = voice.phase === "finalizing";
      for (let i = 0; i < bars.length && i < voice.levels.length; i += 1) {
        const raw = isFinalizing ? 0.14 : voice.levels[i];
        const weighted = Math.max(0.14, Math.min(1, 0.14 + raw * 0.86 * VOICE_WAVE_WEIGHTS[i]));
        bars[i].style.transform = `scaleY(${weighted.toFixed(3)})`;
      }
    }

    function renderVoicePreview() {
      const previewEl = slot.querySelector(".composer-voice-preview");
      if (!previewEl) return;
      if (voice.phase === "idle") {
        previewEl.hidden = true;
        setHTML(previewEl, "");
        return;
      }
      // Shown from the first moment, empty: it is the field while recording, with the field's background.
      previewEl.hidden = false;
      const before = voice.preBefore;
      const after = voice.preAfter;
      const { confirmed, pending } = splitVoicePreview(voice.text, voice.utterances);
      const hasVoice = Boolean(voice.text && voice.text.trim());
      let confirmedFull = "";
      let pendingFull = "";
      let afterFull = "";
      if (!hasVoice) {
        confirmedFull = voice.preDraft;
      } else if (voice.phase === "finalizing") {
        confirmedFull = insertVoiceText(before, after, voice.text).text;
      } else if (confirmed) {
        const trailingSpace = /\s+$/.exec(confirmed)?.[0] || "";
        confirmedFull = joinDraftAndVoice(before, confirmed) + (pending ? trailingSpace : "");
        pendingFull = pending;
        if (after) {
          const tail = pending || confirmed.trim();
          afterFull = (needsSpaceBetween(tail, after) ? " " : "") + after;
        }
      } else {
        confirmedFull = before;
        if (pending) {
          const joined = joinDraftAndVoice(before, pending);
          pendingFull = before ? joined.slice(before.length) : joined;
        }
        if (after) {
          const tail = pending.trim() || before;
          afterFull = (needsSpaceBetween(tail, after) ? " " : "") + after;
        }
      }
      const html = (confirmedFull ? `<span class="voice-confirmed">${esc(confirmedFull)}</span>` : "") +
        (pendingFull ? `<span class="voice-pending">${esc(pendingFull)}</span>` : "") +
        (afterFull ? `<span class="voice-confirmed voice-after">${esc(afterFull)}</span>` : "");
      previewEl.hidden = !html;
      setHTML(previewEl, html);
      previewEl.scrollTop = previewEl.scrollHeight;
    }

    function renderVoiceUI() {
      const row = slot.querySelector(".composer-row");
      const box = slot.querySelector(".composer-box");
      const bar = slot.querySelector(".composer-bar");
      const voiceBar = slot.querySelector(".composer-voice-bar");
      if (!row || !box || !bar || !voiceBar) return;

      const active = voice.phase !== "idle";
      const finalizing = voice.phase === "finalizing";
      const isHold = active && voice.interaction === "hold";
      row.classList.toggle("is-voice", active);
      box.classList.toggle("voice-active", active);
      box.classList.toggle("voice-hold", isHold);
      if (active) {
        box.dataset.voicePhase = voice.phase;
        box.dataset.voiceMode = voice.interaction;
      } else {
        delete box.dataset.voicePhase;
        delete box.dataset.voiceMode;
        delete box.dataset.voiceZone;
      }
      bar.setAttribute("aria-hidden", active ? "true" : "false");
      voiceBar.hidden = !active;

      const cancelBtn = voiceBar.querySelector(".voice-cancel");
      const sendBtn = voiceBar.querySelector(".voice-send");
      const stopBtn = voiceBar.querySelector(".voice-stop");
      const spinning = (mode) => finalizing && voice.finishMode === mode;
      if (cancelBtn) cancelBtn.disabled = finalizing || isHold;
      if (stopBtn) {
        stopBtn.disabled = finalizing || isHold;
        const stopSpinColor = isHold ? ` style="--spin-color:var(--paper)"` : "";
        setHTML(stopBtn, spinning("stop") ? `<span class="spinner sm"${stopSpinColor}></span>` : sfIcon("stop.fill", 11));
      }
      if (sendBtn) {
        sendBtn.disabled = finalizing || isHold;
        setHTML(sendBtn, spinning("send") ? `<span class="spinner sm" style="--spin-color:#ffffff"></span>` : sfIcon("arrow.up", 15));
      }

      updateHoldMagneticVisuals();
      renderVoicePreview();
      renderVoiceWave();
      syncHeight(true);
      scheduleVoiceMetrics();
    }

    function cleanupHoldPointer() {
      const p = voice.holdPointer;
      if (!p) return;
      clearTimeout(p.glowTimer);
      clearTimeout(p.armTimer);
      window.removeEventListener("pointermove", p.onMove, true);
      window.removeEventListener("pointerup", p.onUp, true);
      window.removeEventListener("pointercancel", p.onCancel, true);
      window.removeEventListener("blur", p.onBlur);
      const box = slot.querySelector(".composer-box");
      if (box) box.classList.remove("voice-arming");
      voice.holdPointer = null;
    }

    function exitVoiceToIdle(restorePreDraft) {
      cleanupHoldPointer();
      clearHoldTransforms();
      const restored = voice.preDraft;
      voice.phase = "idle";
      voice.interaction = "tap";
      voice.zone = "send";
      voice.finishMode = "send";
      voice.preDraft = "";
      voice.preBefore = "";
      voice.preAfter = "";
      voice.text = "";
      voice.utterances = [];
      voice.levels = new Array(VOICE_WAVE_BARS).fill(0.08);
      voice.anchorRect = null;
      voice.pointerX = null;
      voice.pointerY = null;
      if (restorePreDraft) {
        setText(restored);
      }
      renderVoiceUI();
    }

    function isVoiceBtnClickValid(voiceBtn, e) {
      if (!voiceBtn || voiceBtn.disabled || voice.phase !== "idle") return false;
      const cs = getComputedStyle(voiceBtn);
      if (cs.visibility === "hidden" || cs.display === "none" || cs.pointerEvents === "none") return false;
      const r = voiceBtn.getBoundingClientRect();
      if (r.width <= 0 || r.height <= 0) return false;
      // Reject pointer clicks whose coordinates fall outside the mic button (e.g. if WebKit
      // retargets an unrelated click onto .voice-btn). Programmatic/keyboard clicks carry (0, 0).
      const hasPoint = e.detail > 0 || e.clientX !== 0 || e.clientY !== 0;
      if (hasPoint) {
        const slop = 12;
        if (e.clientX < r.left - slop || e.clientX > r.right + slop ||
            e.clientY < r.top - slop || e.clientY > r.bottom + slop) {
          return false;
        }
      }
      return true;
    }

    function canVoiceStartClick() {
      if (!voiceEnabled) return false;
      if (state.screen !== "chat" && state.screen !== "home") return false;
      if (state.readOnly || state.sending || dock.hidden) return false;
      if (voice.phase !== "idle") return false;
      if (!inputEl || !slot.contains(inputEl)) return false;
      return true;
    }

    function prepareVoiceDraftSnapshot() {
      setOpenMenu(null);
      closePicker();
      closeComplete();
      showError(null);
      // Capture cursor/selection inside the composer before blurring it, so dictated text inserts
      // at the caret (or replaces the selected range) instead of always appending at the end.
      const preDraft = getText();
      let range = getInputSelectionRange();
      if (!range && savedSelection && savedSelection.text === preDraft) {
        range = { start: savedSelection.start, end: savedSelection.end };
      }
      const start = range ? Math.max(0, Math.min(preDraft.length, range.start)) : preDraft.length;
      const end = range ? Math.max(start, Math.min(preDraft.length, range.end)) : preDraft.length;
      clearDanglingInputSelection();
      if (document.activeElement && typeof document.activeElement.blur === "function") {
        document.activeElement.blur();
      }
      voice.preDraft = preDraft;
      voice.preBefore = preDraft.slice(0, start);
      voice.preAfter = preDraft.slice(end);
      voice.text = "";
      voice.utterances = [];
      voice.levels = new Array(VOICE_WAVE_BARS).fill(0.06);
    }

    function startVoiceClick() {
      if (!canVoiceStartClick()) return;
      cleanupHoldPointer();
      prepareVoiceDraftSnapshot();
      voice.interaction = "tap";
      voice.zone = "send";
      voice.phase = "recording";
      voice.finishMode = "send";
      renderVoiceUI();
      post({ action: "voiceStart", sessionId: state.sessionId || undefined });
    }

    function enterVoiceHold(x, y, notifySwiftStart) {
      if (!canVoiceHoldNow()) return false;
      if (window.SwarmPress && typeof window.SwarmPress.cancelAll === "function") {
        window.SwarmPress.cancelAll();
      }
      pendingFocusTap = null;
      prepareVoiceDraftSnapshot();
      voice.interaction = "hold";
      voice.phase = "recording";
      voice.finishMode = "send";
      voice.pointerX = x;
      voice.pointerY = y;
      voice.zone = resolveVoiceZone(x, y, null, true);
      voiceSprings.stopScale.snap(voice.zone === "stop" ? 1.14 : 0.9);
      voiceSprings.sendScale.snap(voice.zone === "send" ? 1.16 : 0.9);
      voiceSprings.stopX.snap(0);
      voiceSprings.stopY.snap(0);
      voiceSprings.sendX.snap(0);
      voiceSprings.sendY.snap(0);
      voiceSprings.cancelScale.snap(0.8);
      voiceSprings.cancelX.snap(0);
      voiceSprings.cancelY.snap(14);
      renderVoiceUI();
      if (notifySwiftStart) {
        post({ action: "voiceStart", sessionId: state.sessionId || undefined });
      }
      return true;
    }

    function updateVoiceHoldMove(x, y) {
      if (voice.phase !== "recording" || voice.interaction !== "hold") return;
      voice.pointerX = x;
      voice.pointerY = y;
      const prev = voice.zone;
      const next = resolveVoiceZone(x, y, prev, false);
      if (next !== prev) {
        voice.zone = next;
        if (isNative) {
          post({ action: "haptic", style: next === "cancel" ? "light" : "selection" });
        }
      }
      updateHoldMagneticVisuals();
    }

    function endVoiceHold(x, y, cancelled, fromNativeTouch) {
      if (voice.phase !== "recording" || voice.interaction !== "hold") return;
      voice.suppressClickUntil = performance.now() + 400;
      if (cancelled) {
        finishVoiceClick("cancel");
        return;
      }
      const finalZone = (typeof x === "number" && typeof y === "number")
        ? resolveVoiceZone(x, y, voice.zone, false)
        : voice.zone;
      voice.zone = finalZone;
      // On iOS/iPadOS direct finger touch stop leaves the soft keyboard down (matching tap-Stop);
      // on Mac (or non-touch pointer with a hardware keyboard) it focuses the field.
      const isMac = typeof getPlatform === "function" && getPlatform() === "mac";
      voice.editAfter = finalZone === "stop" && (isMac || (!fromNativeTouch && hasHardwareKeyboard()));
      finishVoiceClick(finalZone);
    }

    function handleVoiceGesture(msg) {
      if (!msg || typeof msg !== "object") return;
      const x = typeof msg.x === "number" ? msg.x : 0;
      const y = typeof msg.y === "number" ? msg.y : 0;
      switch (msg.phase) {
        case "began":
          cleanupHoldPointer();
          if (!enterVoiceHold(x, y, false)) {
            post({ action: "voiceCancel" });
          }
          break;
        case "changed":
          updateVoiceHoldMove(x, y);
          break;
        case "ended":
          endVoiceHold(x, y, false, true);
          break;
        case "cancelled":
          if (voice.phase !== "idle") exitVoiceToIdle(true);
          break;
        default:
          break;
      }
    }

    // Web Pointer hold handler: handles Mac Catalyst mouse, iPad trackpad, and browser/Playwright.
    // Direct touches inside the native iOS/iPadOS WKWebView are owned by VoiceHoldTouchMonitor at
    // UIWindow.sendEvent so WebKit's gesture-deferral graph never stalls activation (app-bugs#186/#197).
    // Never calls setPointerCapture (app-bugs#60).
    function canWebPointerHoldFrom(target, pointerType) {
      if (!canVoiceHoldNow()) return false;
      const box = slot.querySelector(".composer-box");
      if (!box || !box.contains(target)) return false;
      if (target.closest(".plus-btn")) return false;
      const sendB = target.closest(".send-btn");
      if (sendB && !sendB.disabled) return false;
      if (target.closest(".voice-btn")) return true;
      const inInput = Boolean(target.closest(".composer-input"));
      const hasText = getText().trim().length > 0;
      // On mouse / iPad trackpad, never hijack a non-empty input so drag-select and clicks stay native.
      if (pointerType === "mouse" && inInput && hasText) return false;
      return true;
    }

    dock.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 || e.ctrlKey) return;
      if (isNative && e.pointerType === "touch") return;
      if (!canWebPointerHoldFrom(e.target, e.pointerType)) return;
      cleanupHoldPointer();
      const pointerId = e.pointerId;
      const startX = e.clientX;
      const startY = e.clientY;
      const box = slot.querySelector(".composer-box");
      const tracker = {
        pointerId,
        startX,
        startY,
        curX: startX,
        curY: startY,
        activated: false,
        glowTimer: 0,
        armTimer: 0,
        onMove(ev) {
          if (ev.pointerId !== pointerId) return;
          tracker.curX = ev.clientX;
          tracker.curY = ev.clientY;
          if (!tracker.activated) {
            if (Math.hypot(ev.clientX - startX, ev.clientY - startY) > VOICE_MOVE_SLOP) {
              cleanupHoldPointer();
            }
            return;
          }
          updateVoiceHoldMove(ev.clientX, ev.clientY);
        },
        onUp(ev) {
          if (ev.pointerId !== pointerId) return;
          const active = tracker.activated;
          cleanupHoldPointer();
          if (active) endVoiceHold(ev.clientX, ev.clientY, false);
        },
        onCancel(ev) {
          if (ev.pointerId !== pointerId) return;
          const active = tracker.activated;
          cleanupHoldPointer();
          if (active) endVoiceHold(ev.clientX, ev.clientY, true);
        },
        onBlur() {
          const active = tracker.activated;
          cleanupHoldPointer();
          if (active) endVoiceHold(null, null, true);
        },
      };
      voice.holdPointer = tracker;
      window.addEventListener("pointermove", tracker.onMove, true);
      window.addEventListener("pointerup", tracker.onUp, true);
      window.addEventListener("pointercancel", tracker.onCancel, true);
      window.addEventListener("blur", tracker.onBlur);
      tracker.glowTimer = setTimeout(() => {
        if (voice.holdPointer === tracker && !tracker.activated && box) {
          box.classList.add("voice-arming");
        }
      }, VOICE_ARM_GLOW_MS);
      tracker.armTimer = setTimeout(() => {
        if (voice.holdPointer !== tracker) return;
        if (box) box.classList.remove("voice-arming");
        tracker.activated = enterVoiceHold(tracker.curX, tracker.curY, true);
        if (!tracker.activated) cleanupHoldPointer();
      }, VOICE_HOLD_MS);
    });

    function finishVoiceClick(action) {
      if (voice.phase !== "recording") return false;
      if (action === "cancel") {
        exitVoiceToIdle(true);
        post({ action: "voiceCancel" });
        return true;
      }
      if (action !== "stop" && action !== "send") return false;
      voice.phase = "finalizing";
      voice.finishMode = action;
      renderVoiceUI();
      post({ action: "voiceEnd", mode: action });
      return true;
    }

    // Enter while no field has the cursor (a keyboard is attached) sends the draft waiting in the composer,
    // e.g. one dictated with the cursor elsewhere. Other keys are left alone: a letter typed with no field
    // focused skips the input method, so it cannot be handed on to the composer as Chinese.
    function handleUnfocusedEnter() {
      if (!inputEl || !slot.contains(inputEl) || dock.hidden || state.readOnly) return false;
      if (voice.phase !== "idle" || openMenu || picker || complete || !hasHardwareKeyboard()) return false;
      const a = document.activeElement;
      if (a && a !== document.body && (a.isContentEditable || /^(INPUT|TEXTAREA|SELECT|BUTTON|A)$/.test(a.tagName))) return false;
      if (!canSendNow()) return false;
      focus();
      submit("steer");
      return true;
    }

    // Enter (and ⌘D) end recording from the keyboard: the text stays in the draft and the box takes the
    // caret, so a second Enter sends it.
    function handleVoiceEnter() {
      if (voice.phase !== "recording") return false;
      voice.editAfter = true;
      return finishVoiceClick("stop");
    }

    // Escape cancels voice recording from the keyboard, restoring the prior draft and returning
    // the caret to the composer wherever a hardware keyboard is attached.
    function handleVoiceEscape() {
      if (voice.phase === "idle") return false;
      const caret = voice.preBefore.length;
      exitVoiceToIdle(true);
      post({ action: "voiceCancel" });
      if (hasHardwareKeyboard()) focusInput(caret);
      return true;
    }

    // Recordings kept on the device that have no text yet (the stream broke, the chat closed mid-recording,
    // a long one was cancelled): one row each above the composer while they are transcribed, or with a
    // retry when that failed. Their text arrives later as a "final" and goes into the draft.
    function formatVoiceSeconds(total) {
      const s = Math.max(0, Math.round(Number(total) || 0));
      return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
    }

    function renderVoiceDrafts() {
      const el = slot.querySelector(".composer-voice-drafts");
      if (!el) return;
      if (!voiceDrafts.length) {
        el.hidden = true;
        setHTML(el, "");
        return;
      }
      el.hidden = false;
      setHTML(el, voiceDrafts.map((d) => {
        const busy = d.state === "transcribing";
        const status = busy ? "Transcribing" : (d.state === "failed" ? "Not transcribed" : "");
        return `<div class="voice-draft glass" data-id="${esc(d.id)}">
          ${sym("graphic_eq", 18)}
          <span class="voice-draft-label">Recording ${formatVoiceSeconds(d.seconds)}</span>
          <span class="voice-draft-status">${busy ? `<span class="spinner sm"></span>` : ""}${status}</span>
          ${busy ? "" : `<button class="voice-draft-btn" type="button" data-voice-draft="transcribe" aria-label="Transcribe recording">${sym("refresh", 18)}</button>`}
          <button class="voice-draft-btn" type="button" data-voice-draft="discard" aria-label="Discard recording">${sfIcon("xmark", 13)}</button>
        </div>`;
      }).join(""));
      syncHeight(true);
    }

    function handleVoiceEvent(msg) {
      if (!msg || typeof msg !== "object") return;
      switch (msg.kind) {
        case "drafts": {
          voiceDrafts = Array.isArray(msg.items) ? msg.items : [];
          renderVoiceDrafts();
          break;
        }
        case "level": {
          if (voice.phase !== "recording") return;
          const lvl = Math.max(0, Math.min(1, Number(msg.level) || 0));
          // Symmetric center-out wave: push new sample into the center and ripple outward
          const next = voice.levels.slice();
          const mid = Math.floor(VOICE_WAVE_BARS / 2);
          for (let i = 0; i < mid - 1; i += 1) next[i] = next[i + 1];
          for (let i = VOICE_WAVE_BARS - 1; i > mid; i -= 1) next[i] = next[i - 1];
          const live = Math.max(0.06, lvl);
          next[mid - 1] = live;
          next[mid] = live;
          voice.levels = next;
          renderVoiceWave();
          break;
        }
        case "partial": {
          if (voice.phase === "idle") return;
          voice.text = String(msg.text || "");
          voice.utterances = Array.isArray(msg.utterances) ? msg.utterances : [];
          renderVoicePreview();
          syncHeight(true);
          break;
        }
        case "finalizing": {
          if (voice.phase === "idle") return;
          voice.phase = "finalizing";
          if (msg.mode === "send" || msg.mode === "stop") voice.finishMode = msg.mode;
          renderVoiceUI();
          break;
        }
        case "final": {
          // The device keeps the recording until the text is in the draft; tell it once it is.
          const ack = () => { if (msg.draftId) post({ action: "voiceDelivered", draftId: String(msg.draftId) }); };
          if (voice.phase === "idle") {
            // A recording that outlived its composer, transcribed from the device's copy: add it to the draft.
            const recovered = String(msg.text || "").trim();
            if (recovered && !inputEl) return;
            if (recovered) {
              if (msg.audioPath) voiceRecordings.push(String(msg.audioPath));
              setText(joinDraftAndVoice(getText(), recovered));
              scheduleDraftSync();
            }
            ack();
            return;
          }
          ack();
          const mode = (msg.mode === "send" || msg.mode === "stop") ? msg.mode : voice.finishMode;
          const pre = voice.preDraft;
          const preBefore = voice.preBefore;
          const preAfter = voice.preAfter;
          const finalVoice = String(msg.text || "").trim();
          exitVoiceToIdle(false);
          if (finalVoice && msg.audioPath) voiceRecordings.push(String(msg.audioPath));
          if (mode === "send") {
            if (!finalVoice) {
              setText(pre);
              return;
            }
            const { text: combined } = insertVoiceText(preBefore, preAfter, finalVoice);
            setText(combined);
            submit("steer");
            return;
          }
          if (!finalVoice) {
            setText(pre);
            if (voice.editAfter) {
              focusInput(preBefore.length);
            } else {
              savedSelection = { start: preBefore.length, end: preBefore.length, text: pre };
              pendingVoiceCaret = { offset: preBefore.length, text: pre };
            }
            voice.editAfter = false;
            scheduleDraftSync();
            return;
          }
          const { text: combined, caret } = insertVoiceText(preBefore, preAfter, finalVoice);
          setText(combined);
          // The stop button leaves the keyboard down; a tap on the field or Enter/⌘D ended it to edit.
          if (voice.editAfter) {
            focusInput(caret);
          } else {
            savedSelection = { start: caret, end: caret, text: combined };
            pendingVoiceCaret = { offset: caret, text: combined };
          }
          voice.editAfter = false;
          scheduleDraftSync();
          break;
        }
        case "cancelled": {
          if (voice.phase === "idle") return;
          exitVoiceToIdle(true);
          break;
        }
        case "error": {
          const wasActive = voice.phase !== "idle";
          if (wasActive) exitVoiceToIdle(true);
          showError(msg.message || "Voice input failed", 4000);
          break;
        }
        default:
          break;
      }
    }

    // A call in the middle of a change can measure a passing height: ending voice input drops the
    // voice bar (shorter) and then fills in the text (as tall as before), in one task. The
    // ResizeObserver sees no change across that task and never corrects it, so the box stayed placed
    // for the shorter height and hung below the window (the user, Mac, build 314). Each call therefore
    // measures once more in the next frame, before it is painted.
    let remeasure = 0;
    function syncHeight(notify) {
      const h = dock.hidden ? 0 : Math.ceil(dock.getBoundingClientRect().height);
      if (h !== lastDockHeight) {
        lastDockHeight = h;
        document.documentElement.style.setProperty("--dock-height", `${h}px`);
        if (notify && onHeightChange) onHeightChange(h);
      }
      syncMask();
      scheduleVoiceMetrics();
      if (!remeasure) {
        remeasure = requestAnimationFrame(() => {
          syncHeight(true);
          remeasure = 0;
        });
      }
      return h;
    }

    let ro = null;
    function observeComposerBody() {
      if (!ro) return;
      const next = getComposerBody();
      if (next === observedBodyEl) return;
      if (observedBodyEl) ro.unobserve(observedBodyEl);
      observedBodyEl = next;
      if (observedBodyEl) ro.observe(observedBodyEl, { box: "border-box" });
    }

    if (typeof ResizeObserver !== "undefined") {
      ro = new ResizeObserver(() => {
        syncHeight(true);
      });
      // Border box: the safe area and keyboard inset are the dock's padding, and a padding change alone
      // must update the height too (with the content box the variable kept the old height, so the last
      // line ran under the composer and the jump-to-bottom button sat on it).
      ro.observe(dock, { box: "border-box" });
    }

    function handleEscape() {
      if (complete) {
        dismissComplete();
        return true;
      }
      if (handleVoiceEscape()) {
        return true;
      }
      if (openMenu) {
        setOpenMenu(null);
        return true;
      }
      if (picker) {
        closePicker();
        return true;
      }
      if (!state.readOnly && state.screen === "chat" && state.working) {
        stop();
        return true;
      }
      return false;
    }

    function configureLayoutSig(s) {
      const mSig = (s.models || []).map((m) => (m && m.id ? `${m.id}:${m.name || m.label || ""}` : "")).join(",");
      const eSig = (s.engines || []).map((e) => (e ? `${e.mode}:${e.name}:${e.model || ""}:${(e.models || []).length}` : "")).join(",");
      return `${s.screen}|${s.sessionId || ""}|${s.readOnly ? 1 : 0}|${s.readOnlyText || ""}|${s.placeholder || ""}|` +
        `${s.model || ""}|${mSig}|${s.homeMode || ""}|${eSig}|` +
        `${s.engine || ""}|${s.error || ""}`;
    }
    function configureBtnSig(s) {
      return `${s.screen}|${s.working ? 1 : 0}|${s.sending ? 1 : 0}|${s.stopping ? 1 : 0}|${s.readOnly ? 1 : 0}`;
    }
    let lastLayoutSig = "";
    let lastBtnSig = "";

    window.addEventListener("resize", scheduleVoiceMetrics);
    window.addEventListener("swarm:viewport", scheduleVoiceMetrics);
    if (window.visualViewport) {
      window.visualViewport.addEventListener("resize", scheduleVoiceMetrics);
      window.visualViewport.addEventListener("scroll", scheduleVoiceMetrics);
    }

    return {
      configure(next, optsCfg) {
        const sessionChanged = next.screen !== state.screen || next.sessionId !== state.sessionId;
        const hasDraft = Boolean(optsCfg && typeof optsCfg.draft === "string");
        if (sessionChanged && draftTimer) {
          clearTimeout(draftTimer);
          draftTimer = null;
          if ((state.screen === "chat" && state.sessionId) || state.screen === "home") {
            post({ action: "draftChanged", sessionId: state.screen === "home" ? "" : state.sessionId, text: getText() });
          }
        }
        state = Object.assign({}, state, next);
        if (sessionChanged || state.readOnly) {
          resetDrag();
          if (voice.phase !== "idle") exitVoiceToIdle(true);
        }
        const layoutSig = configureLayoutSig(state);
        const btnSig = configureBtnSig(state);
        const dockOk = state.screen === "none" ? dock.hidden : !dock.hidden;
        const scaffoldOk = state.screen === "none" || state.readOnly ? dockOk : (dockOk && Boolean(inputEl && slot.contains(inputEl)));
        if (!sessionChanged && !hasDraft && scaffoldOk && layoutSig === lastLayoutSig) {
          if (btnSig !== lastBtnSig) {
            lastBtnSig = btnSig;
            syncActionButton();
          }
          return;
        }
        lastLayoutSig = layoutSig;
        lastBtnSig = btnSig;
        ensureScaffold();
        if (sessionChanged) {
          attachments = [];
          errorText = null;
          openMenu = null;
          picker = null;
          lastWasKill = false;
          savedSelection = null;
          mentions = [];
          closeComplete();
          renderAttachments();
          renderError();
          if (!hasDraft) {
            setText("");
          }
        }
        if (hasDraft) {
          setText(optsCfg.draft);
        }
        syncHeight(false);
      },
      // Adds the quote at the end of the draft and leaves the caret on a new line under it.
      // `unique`: a quote the draft already holds is not added again. `focus: false` (a swipe on
      // touch) leaves the keyboard down. Returns whether the draft changed.
      insertQuote(rawText, opts = {}) {
        if (state.screen !== "chat" || state.readOnly) return false;
        const quoted = quoteLines(rawText);
        if (!quoted) return false;
        const draft = getText().replace(/\s+$/, "");
        if (opts.unique && `\n${draft}\n`.includes(`\n${quoted}\n`)) return false;
        setText(`${draft ? draft + "\n\n" : ""}${quoted}\n\u200b`);
        if (opts.focus !== false) focus();
        syncHeight(false);
        scheduleDraftSync();
        return true;
      },
      appendAttachments: appendNativeAttachments,
      addFiles,
      focus,
      submit,
      clearDraft,
      handleEscape,
      handleVoiceEnter,
      handleVoiceEscape,
      handleUnfocusedEnter,
      isComposingRecently: () => composing || (performance.now() - compositionEndedAt < 80),
      isInputFocused: () => Boolean(inputEl && document.activeElement === inputEl),
      repositionMenus,
      /** Opens + (native menu) or the model picker (self-check launch argument -menu). */
      openMenu: (which) => (which === "plus" ? openNativeMenu(which) : openPicker("model")),
      pickMenu,
      pickModel,
      setStopping(on) {
        if (Boolean(state.stopping) === Boolean(on)) return;
        state.stopping = Boolean(on);
        syncActionButton();
      },
      setVoiceEnabled(on) {
        voiceEnabled = Boolean(on);
        if (!voiceEnabled && voice.phase !== "idle") exitVoiceToIdle(true);
        syncActionButton();
      },
      // The Voice Input command (⌘D): starts recording, or stops it like Enter.
      toggleVoice() {
        if (!voiceEnabled) return;
        if (voice.phase === "idle") startVoiceClick();
        else handleVoiceEnter();
      },
      getAttachments: () => attachments.slice(),
      getText,
      syncHeight: () => {
        syncHeight(false);
        scheduleVoiceMetrics();
      },
      refreshVoiceMetrics: () => scheduleVoiceMetrics(),
      handleVoiceEvent,
      handleVoiceGesture,
      getVoiceState: () => ({
        phase: voice.phase,
        interaction: voice.interaction,
        zone: voice.zone,
        finishMode: voice.finishMode,
        preDraft: voice.preDraft,
        text: voice.text,
      }),
    };
  }

  window.SwarmComposer = { create: createComposer, prettyModel, groupModels, closestVariant };
})();
