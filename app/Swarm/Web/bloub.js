// Agents' and conversations' marks: a bloub (github.com/jeremy-prt/bloub) in the member's color,
// its shape and face picked by the app. Same tables (`bloub-data.js`), drawing and motion as
// `Bloub.swift`, on the same clock and seed, so one agent moves in step everywhere it shows, in the
// page and in the native rows around it.
(() => {
  "use strict";
  const data = window.BLOUB_DATA || null;

  const HALF = 112; // half the drawn box, in ball-radius-100 units: room for the triangle's tip
  const r1 = (v) => Math.round(v * 10) / 10;
  const REST = [28.49, 28.62]; // where bloub rests its gaze: yaw right, pitch up, degrees

  // --- Double Dew Translucent Gummy material (the user picked 20% Double Dew, 2026-12-06) ---
  // Three intensity tiers matching `Marks.swift` bit-for-bit:
  //   - "flat":    inline `@id` mentions, compact rows — 0% pure flat (zero extra SVG nodes).
  //   - "sidebar": chat list rows — 65% translucent gummy with single dew highlight.
  //   - "page":    chat live avatar, Overview, IconPicker, graphs, notifications — 100% Double Dew.
  // Zero border cushion ring, zero drop shadow, zero blur filters. Shared gradients live in one
  // hidden `#bloub-defs` SVG and update in place when Light/Dark changes, keeping 30 fps frames free.
  const SVG_NS = "http://www.w3.org/2000/svg";
  const CR = 0.20;
  const SIDEBAR_POWER = 0.65;
  const PAGE_POWER = 1.00;
  const HIGHLIGHT_ANCHOR = {
    cercle:   { x: -42, y: -48, rot: -34, sx: 1.00, sy: 1.00 },
    galet:    { x: -44, y: -40, rot: -26, sx: 0.96, sy: 0.94 },
    squircle: { x: -46, y: -50, rot: -34, sx: 0.94, sy: 0.94 },
    capsule:  { x: -50, y: -32, rot: -20, sx: 0.92, sy: 0.84 },
    hexagone: { x: -40, y: -46, rot: -34, sx: 0.92, sy: 0.92 },
    goutte:   { x: -24, y: -22, rot: -42, sx: 0.80, sy: 0.82 },
    nuage:    { x: -40, y: -38, rot: -28, sx: 0.90, sy: 0.88 },
    triangle: { x: -24, y: -12, rot: -52, sx: 0.84, sy: 0.80 },
  };
  const normalizeTier = (t) => (t === "page" || t === "sidebar" ? t : "flat");
  const tierCode = (t) => (t === "page" ? "p" : "s");
  const s2l = (c) => (c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4));
  const l2s = (c) => { const v = Math.max(0, c); return v <= 0.0031308 ? 12.92 * v : 1.055 * Math.pow(v, 1 / 2.4) - 0.055; };
  function normalizeHex(hex) {
    let s = String(hex || "").trim().replace(/^#/, "");
    if (s.length === 3) s = s[0] + s[0] + s[1] + s[1] + s[2] + s[2];
    return /^[0-9a-fA-F]{6}$/.test(s) ? s.toLowerCase() : "8e8e93";
  }
  function rgbToHex(r, g, b) {
    const cl = (v) => Math.max(0, Math.min(255, Math.round(v * 255)));
    return "#" + [r, g, b].map((v) => cl(v).toString(16).padStart(2, "0")).join("").toUpperCase();
  }
  function rgbToOklch(r, g, b) {
    const lr = s2l(r), lg = s2l(g), lb = s2l(b);
    const l = Math.cbrt(0.4122214708 * lr + 0.5363325363 * lg + 0.0514459929 * lb);
    const m = Math.cbrt(0.2119034982 * lr + 0.6806995451 * lg + 0.1073969566 * lb);
    const s = Math.cbrt(0.0883024619 * lr + 0.2817188376 * lg + 0.6299787005 * lb);
    const L = 0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s;
    const A = 1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s;
    const B = 0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s;
    return [L, Math.hypot(A, B), ((Math.atan2(B, A) * 180) / Math.PI + 360) % 360];
  }
  function oklchToLinear(L, C, H) {
    const hr = (H * Math.PI) / 180, A = C * Math.cos(hr), B = C * Math.sin(hr);
    const l_ = L + 0.3963377774 * A + 0.2158037573 * B;
    const m_ = L - 0.1055613458 * A - 0.0638541728 * B;
    const s_ = L - 0.0894841775 * A - 1.2914855480 * B;
    const l = l_ * l_ * l_, m = m_ * m_ * m_, s = s_ * s_ * s_;
    return [
      +4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
      -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
      -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s,
    ];
  }
  function oklchToRgbSafe(L, C, H) {
    const ok = (c) => c[0] >= 0 && c[0] <= 1 && c[1] >= 0 && c[1] <= 1 && c[2] >= 0 && c[2] <= 1;
    let rgb = oklchToLinear(L, C, H);
    if (ok(rgb)) return rgb.map(l2s);
    let lo = 0, hi = C;
    for (let i = 0; i < 10; i++) {
      const mid = (lo + hi) / 2;
      if (ok(oklchToLinear(L, mid, H))) lo = mid; else hi = mid;
    }
    return oklchToLinear(L, lo, H).map(l2s);
  }
  function shiftOklch(L, C, H, dL, cMul, dH, minL, maxL) {
    const cm = Math.min(1, Math.max(0, (C - 0.015) / 0.04));
    const nL = Math.max(minL, Math.min(maxL, L + dL));
    const nC = Math.max(0, C * (1 + (cMul - 1) * cm));
    const nH = (H + dH * cm + 360) % 360;
    return rgbToHex(...oklchToRgbSafe(nL, nC, nH));
  }
  const shadeCache = new Map();
  function shadeStops(hex6, tier, dark) {
    const tc = tierCode(tier);
    const key = `${hex6}|${tc}|${dark ? 1 : 0}`;
    if (shadeCache.has(key)) return shadeCache.get(key);
    const n = parseInt(hex6, 16);
    const r = ((n >> 16) & 255) / 255, g = ((n >> 8) & 255) / 255, b = (n & 255) / 255;
    const [L, C, H] = rgbToOklch(r, g, b);
    const p = tier === "page" ? PAGE_POWER : SIDEBAR_POWER;
    const hiScale = Math.pow(Math.max(0.18, 1 - L), 0.66) * 1.56;
    const loScale = Math.pow(Math.max(0.30, L), 0.84) * (dark ? 0.84 : 1.02);
    let hHi = 3, hLo = -5;
    if (H >= 38 && H <= 108) { hHi = 3; hLo = -11; }
    else if (H > 108 && H <= 255) { hHi = -5; hLo = 7; }
    const crown = shiftOklch(L, C, H, 0.145 * p * hiScale, 0.95, hHi, 0.30, 0.97);
    const juicy = shiftOklch(L, C, H, -0.105 * p * loScale, 1.18, hLo, dark ? 0.28 : 0.25, 0.93);
    const glowOut = shiftOklch(L, C, H, 0.105 * p * hiScale, 1.22, hHi * 0.7, 0.34, 0.96);
    const sssCore = shiftOklch(L, C, H, 0.165 * p * hiScale, 1.16, hHi * 0.9, 0.36, 0.97);
    const out = { crown, mid: "#" + hex6.toUpperCase(), juicy, glowOut, sssCore, L };
    if (shadeCache.size > 256) shadeCache.clear();
    shadeCache.set(key, out);
    return out;
  }
  function isDarkTheme() {
    if (typeof document !== "undefined" && document.documentElement) {
      const t = document.documentElement.getAttribute("data-theme");
      if (t === "dark") return true;
      if (t === "light") return false;
    }
    return typeof window !== "undefined" && window.matchMedia
      ? window.matchMedia("(prefers-color-scheme: dark)").matches
      : false;
  }
  let defsSvg = null, defsEl = null;
  const bodyGrads = new Map(); // `${hex6}-${tc}` -> SVGRadialGradientElement
  const dotGrads = new Map();  // `${hex6}-${tc}` -> SVGRadialGradientElement
  const sssGrads = new Map();  // `${hex6}-${tc}` -> SVGRadialGradientElement
  const hlGrads = new Map();   // `${tc}${bright}` -> SVGRadialGradientElement
  let clipUid = 0;

  function makeSvgEl(tag, attrs) {
    const el = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, String(v));
    return el;
  }
  function ensureDefs() {
    if (typeof document === "undefined" || !document.body) return null;
    if (defsSvg && defsSvg.isConnected) return defsEl;
    defsSvg = document.getElementById("bloub-defs");
    if (!defsSvg) {
      defsSvg = makeSvgEl("svg", { id: "bloub-defs", "aria-hidden": "true" });
      defsSvg.style.cssText = "position:absolute;width:0;height:0;overflow:hidden;pointer-events:none";
      defsEl = makeSvgEl("defs", {});
      defsSvg.appendChild(defsEl);
      document.body.appendChild(defsSvg);
    } else {
      defsEl = defsSvg.querySelector("defs") || defsSvg.appendChild(makeSvgEl("defs", {}));
    }
    bodyGrads.clear();
    dotGrads.clear();
    sssGrads.clear();
    hlGrads.clear();
    return defsEl;
  }
  function applyBodyStops(grad, hex6, tier, dark) {
    const st = shadeStops(hex6, tier, dark);
    const stops = grad.children;
    stops[0].setAttribute("stop-color", st.crown);
    stops[1].setAttribute("stop-color", st.mid);
    stops[2].setAttribute("stop-color", st.juicy);
    stops[3].setAttribute("stop-color", st.glowOut);
  }
  function ensureBodyGrad(hex6, tier) {
    const tc = tierCode(tier);
    const gk = `${hex6}-${tc}`;
    const id = `bloub-bg-${gk}`;
    const d = ensureDefs();
    if (!d) return id;
    if (!bodyGrads.has(gk)) {
      const g = makeSvgEl("radialGradient", { id, gradientUnits: "userSpaceOnUse", cx: "-28", cy: "-38", r: "154" });
      g.appendChild(makeSvgEl("stop", { offset: "0%" }));
      g.appendChild(makeSvgEl("stop", { offset: "40%" }));
      g.appendChild(makeSvgEl("stop", { offset: "80%" }));
      g.appendChild(makeSvgEl("stop", { offset: "100%" }));
      applyBodyStops(g, hex6, tier, isDarkTheme());
      d.appendChild(g);
      bodyGrads.set(gk, { g, hex6, tier });
    }
    return id;
  }
  function ensureDotGrad(hex6, tier) {
    const tc = tierCode(tier);
    const gk = `${hex6}-${tc}`;
    const id = `bloub-dt-${gk}`;
    const d = ensureDefs();
    if (!d) return id;
    if (!dotGrads.has(gk)) {
      const g = makeSvgEl("radialGradient", { id, cx: "34%", cy: "28%", r: "74%" });
      g.appendChild(makeSvgEl("stop", { offset: "0%" }));
      g.appendChild(makeSvgEl("stop", { offset: "40%" }));
      g.appendChild(makeSvgEl("stop", { offset: "80%" }));
      g.appendChild(makeSvgEl("stop", { offset: "100%" }));
      applyBodyStops(g, hex6, tier, isDarkTheme());
      d.appendChild(g);
      dotGrads.set(gk, { g, hex6, tier });
    }
    return id;
  }
  function applySssStops(grad, hex6, tier, dark) {
    const st = shadeStops(hex6, tier, dark);
    const p = tier === "page" ? PAGE_POWER : SIDEBAR_POWER;
    const sssA = Math.min(0.58, (tier === "page" ? 0.48 : 0.30) * p);
    const stops = grad.children;
    stops[0].setAttribute("stop-color", st.sssCore);
    stops[0].setAttribute("stop-opacity", sssA.toFixed(3));
    stops[1].setAttribute("stop-color", st.glowOut);
    stops[1].setAttribute("stop-opacity", (sssA * 0.34).toFixed(3));
    stops[2].setAttribute("stop-color", st.mid);
    stops[2].setAttribute("stop-opacity", "0");
  }
  function ensureSssGrad(hex6, tier) {
    const tc = tierCode(tier);
    const gk = `${hex6}-${tc}`;
    const id = `bloub-ss-${gk}`;
    const d = ensureDefs();
    if (!d) return id;
    if (!sssGrads.has(gk)) {
      const g = makeSvgEl("radialGradient", { id, gradientUnits: "userSpaceOnUse", cx: "18", cy: "68", r: "78" });
      g.appendChild(makeSvgEl("stop", { offset: "0%" }));
      g.appendChild(makeSvgEl("stop", { offset: "56%" }));
      g.appendChild(makeSvgEl("stop", { offset: "100%" }));
      applySssStops(g, hex6, tier, isDarkTheme());
      d.appendChild(g);
      sssGrads.set(gk, { g, hex6, tier });
    }
    return id;
  }
  function ensureHlGrad(tier, L) {
    const tc = tierCode(tier);
    const bright = L > 0.74 ? "1" : "0";
    const hk = `${tc}${bright}`;
    const id = `bloub-hl-${hk}`;
    const d = ensureDefs();
    if (!d) return id;
    if (!hlGrads.has(hk)) {
      const p = tier === "page" ? PAGE_POWER : SIDEBAR_POWER;
      const yDamp = bright === "1" ? 0.78 : 1.0;
      const peakA = Math.min(0.78, (tier === "page" ? (0.48 + CR * 0.22) : (0.36 + CR * 0.16)) * p * yDamp);
      const coreStop = Math.round(12 + CR * 72);
      const midStop = Math.round(coreStop + (96 - coreStop) * 0.55);
      const edgeStop = Math.round(98 - (1 - CR) * 2);
      const coreA = peakA * (0.68 + CR * 0.24);
      const midA = peakA * (0.28 + CR * 0.50);
      const g = makeSvgEl("radialGradient", { id, cx: "46%", cy: "44%", r: "54%" });
      g.appendChild(makeSvgEl("stop", { offset: "0%", "stop-color": "#fff", "stop-opacity": peakA.toFixed(3) }));
      g.appendChild(makeSvgEl("stop", { offset: `${coreStop}%`, "stop-color": "#fff", "stop-opacity": coreA.toFixed(3) }));
      g.appendChild(makeSvgEl("stop", { offset: `${midStop}%`, "stop-color": "#fff", "stop-opacity": midA.toFixed(3) }));
      g.appendChild(makeSvgEl("stop", { offset: `${edgeStop}%`, "stop-color": "#fff", "stop-opacity": "0" }));
      d.appendChild(g);
      hlGrads.set(hk, g);
    }
    return id;
  }
  function syncThemeDefs() {
    if (!defsSvg || !defsSvg.isConnected) return;
    const dark = isDarkTheme();
    for (const { g, hex6, tier } of bodyGrads.values()) applyBodyStops(g, hex6, tier, dark);
    for (const { g, hex6, tier } of dotGrads.values()) applyBodyStops(g, hex6, tier, dark);
    for (const { g, hex6, tier } of sssGrads.values()) applySssStops(g, hex6, tier, dark);
  }
  if (typeof window !== "undefined" && window.matchMedia) {
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    if (mq.addEventListener) mq.addEventListener("change", syncThemeDefs);
  }
  if (typeof MutationObserver !== "undefined" && typeof document !== "undefined" && document.documentElement) {
    new MutationObserver(syncThemeDefs).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  }

  // Closed Catmull-Rom through the outline points, tension 1/6 (bloub's `closedPath`).
  function outline(b) {
    const n = b.length / 2;
    const p = (i) => [b[((i + n) % n) * 2], b[((i + n) % n) * 2 + 1]];
    let d = `M${b[0]} ${b[1]}`;
    for (let i = 0; i < n; i++) {
      const [x0, y0] = p(i - 1), [x1, y1] = p(i), [x2, y2] = p(i + 1), [x3, y3] = p(i + 2);
      d += `C${r1(x1 + (x2 - x0) / 6)} ${r1(y1 + (y2 - y0) / 6)} ${r1(x2 - (x3 - x1) / 6)} ${r1(y2 - (y3 - y1) / 6)} ${x2} ${y2}`;
    }
    return d + "Z";
  }

  const frames = new Map();
  function frame(shape, face) {
    const key = `${shape}/${face}`;
    if (!frames.has(key)) {
      const f = data.rest[key] || data.rest["cercle/neutre"];
      const n = f.e.length || 1, m = f.b.length / 2;
      frames.set(key, {
        d: outline(f.b), b: f.b, eyes: f.e, g: f.g || [],
        mid: [f.e.reduce((v, e) => v + e[6], 0) / n, f.e.reduce((v, e) => v + e[7], 0) / n],
        center: [f.b.filter((_, i) => i % 2 === 0).reduce((v, x) => v + x, 0) / m, f.b.filter((_, i) => i % 2).reduce((v, y) => v + y, 0) / m],
        shift: new Map(), safe: new Map(),
      });
    }
    return frames.get(key);
  }

  function inside(b, x, y) {
    let c = false;
    for (let i = 0, n = b.length / 2, j = n - 1; i < n; j = i++) {
      const xi = b[i * 2], yi = b[i * 2 + 1], xj = b[j * 2], yj = b[j * 2 + 1];
      if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) c = !c;
    }
    return c;
  }

  // bloub keeps the eyes on a sphere: a turned head moves, narrows and tilts them. The tables hold
  // the eyes at each point of a 15 degree gaze grid; in between, interpolate.
  function cell(arr, v) {
    v = Math.min(arr[arr.length - 1], Math.max(arr[0], v));
    const i = Math.min(arr.length - 2, Math.floor((v - arr[0]) / (arr[1] - arr[0])));
    return [i, (v - arr[i]) / (arr[i + 1] - arr[i])];
  }
  function eyesAt(f, yaw, pitch) {
    const Y = data.gaze.yaw, P = data.gaze.pitch, g = f.g, np = P.length;
    if (f.eyes.length !== 2 || g.length !== Y.length * np * 16) return f.eyes;
    const [yi, yt] = cell(Y, yaw), [pi, pt] = cell(P, pitch);
    const at = (a, b) => (a * np + b) * 16;
    const n00 = at(yi, pi), n01 = at(yi, pi + 1), n10 = at(yi + 1, pi), n11 = at(yi + 1, pi + 1);
    return [0, 1].map((e) => Array.from({ length: 8 }, (_, j) => {
      const o = e * 8 + j;
      return (g[n00 + o] * (1 - pt) + g[n01 + o] * pt) * (1 - yt) + (g[n10 + o] * (1 - pt) + g[n11 + o] * pt) * yt;
    }));
  }

  // Small marks get a bigger face, spacing included, and the face moves in toward the middle by as
  // much: at 12 to 24 points bloub's own eyes would be two specks, grown in place they would run
  // together, and grown where they sit they would leave the body.
  const eyeScale = (size) => (size <= 24 ? 1.35 : size <= 40 ? 1.2 : 1);

  /** Each eye as [a, b, c, d, tx, ty, w, h], before the face is pulled in (`shiftOf`). */
  const EYE = 1.1;
  function rawEyes(f, k, yaw, pitch, open) {
    const [mx, my] = f.mid;
    const base = yaw === REST[0] && pitch === REST[1] ? f.eyes : eyesAt(f, yaw, pitch);
    return base.map(([w, h, a, b, c, d, ex, ey]) => [a * k, b * k * open, c * k, d * k * open, mx / k + (ex - mx) * k, my / k + (ey - my) * k, w * EYE, h * EYE]);
  }
  // bloub's capsules, a size up: big enough for the lids' shapes to read in a sidebar row.
  /** Both eyes inside the outline with a little body around them. */
  function fits(f, eyes, [dx, dy]) {
    const M = 7;
    return eyes.every(([a, b, c, d, tx, ty, w, h]) =>
      [[w / 2 + M, 0], [-w / 2 - M, 0], [0, h / 2 + M], [0, -h / 2 - M]].every(([u, v]) => inside(f.b, a * u + c * v + tx + dx, b * u + d * v + ty + dy)));
  }
  /** Some shapes (the cloud, the drop) can't hold a grown face where it rests: pull the face toward
   *  the body's middle, in tenths, until the resting eyes fit. */
  function shiftOf(f, k) {
    if (!f.shift.has(k)) {
      const eyes = rawEyes(f, k, REST[0], REST[1], 1);
      const [mx, my] = [f.mid[0] / k, f.mid[1] / k], [cx, cy] = f.center;
      let s = [0, 0];
      for (let q = 0; q <= 10; q++) {
        s = [(cx - mx) * q / 10, (cy - my) * q / 10];
        if (fits(f, eyes, s)) break;
      }
      f.shift.set(k, s);
    }
    return f.shift.get(k);
  }
  function placeEyes(f, k, yaw, pitch, open) {
    const [dx, dy] = shiftOf(f, k);
    return rawEyes(f, k, yaw, pitch, open).map((e) => [e[0], e[1], e[2], e[3], e[4] + dx, e[5] + dy, e[6], e[7]]);
  }
  /** A gaze the eyes can reach without leaving the face: pulled back toward rest as little as needed. */
  const SAFE_CACHE_MAX = 256;
  function safeGaze(f, k, yaw, pitch) {
    const qy = Math.round(yaw * 2) / 2, qp = Math.round(pitch * 2) / 2;
    const key = `${k}:${qy}:${qp}`;
    const cached = f.safe.get(key);
    if (cached !== undefined) {
      f.safe.delete(key);
      f.safe.set(key, cached);
      return cached;
    }
    const s = shiftOf(f, k);
    const at = (q) => [REST[0] + q * (qy - REST[0]), REST[1] + q * (qp - REST[1])];
    let out = [qy, qp];
    if (!fits(f, rawEyes(f, k, qy, qp, 1), s)) {
      let lo = 0, hi = 1;
      for (let j = 0; j < 10; j++) { const q = (lo + hi) / 2, g = at(q); if (fits(f, rawEyes(f, k, g[0], g[1], 1), s)) lo = q; else hi = q; }
      out = at(lo);
    }
    if (f.safe.size >= SAFE_CACHE_MAX) f.safe.delete(f.safe.keys().next().value);
    f.safe.set(key, out);
    return out;
  }

  // --- motion (Bloub.swift has the same, step for step) --------------------------------------
  // At rest the eyes look up and to the right and stay still. Working, the head turns unhurriedly to
  // look about, overshoots a touch and settles, drifts while it holds, leans toward where it looks
  // and bobs at each turn, often blinking as it turns. Watching a background task, it looks down at
  // it, follows it slowly and blinks now and then. Speaking, it becomes three hopping dots.
  const hash = (s) => { let h = 2166136261; for (const c of s) { h ^= c.codePointAt(0); h = Math.imul(h, 16777619); } return h >>> 0; };
  function rnd(seed, i, j) {
    let x = (seed ^ Math.imul(i + 1013, 0x9e3779b1) ^ Math.imul(j + 7, 0x85ebca77)) >>> 0;
    x ^= x >>> 16; x = Math.imul(x, 0x7feb352d) >>> 0; x ^= x >>> 15; x = Math.imul(x, 0x846ca68b) >>> 0; x ^= x >>> 16;
    return (x >>> 0) / 4294967296;
  }
  const WORKING = { hold: 0.9, spread: 1.4, turn: 0.65, back: 0.6, drift: 1 };
  const WATCHING = { hold: 2.2, spread: 1.4, turn: 0.8, back: 0, drift: 0.5 };
  function slot(s, seed, t) {
    const mean = s.hold + s.spread / 2;
    const start = (j) => j * mean + rnd(seed, j, 2) * (mean - s.turn) * 0.8;
    let i = Math.floor(t / mean);
    if (t < start(i)) i -= 1;
    return [i, t - start(i), start(i)];
  }
  // Blinks: 0.17 s, closing faster than opening. Each agent blinks only in its own lane of a 3 s
  // cycle (12 lanes of 0.25 s), so two agents never blink together unless they share a lane.
  const BLINK = 0.17, LANE = 0.25, LANES = 12;
  const lid = (q) => (q < 0 || q > 1 ? 1 : q < 0.45 ? 1 - q / 0.45 : (q - 0.45) / 0.55);
  const inLane = (seed, at) => {
    const lane = seed % LANES, cycle = LANE * LANES;
    return Math.ceil((at - lane * LANE) / cycle) * cycle + lane * LANE;
  };
  function blink(m, seed, t) {
    if (m === "working") {
      // most turns blink, in the first lane after the turn starts (which can fall in the next hold)
      const [i, , s0] = slot(WORKING, seed, t);
      let out = rnd(seed, i, 11) < 0.6 ? lid((t - inLane(seed, s0)) / BLINK) : 1;
      const [, , p0] = slot(WORKING, seed, s0 - 0.01);
      if (rnd(seed, i - 1, 11) < 0.6) out = Math.min(out, lid((t - inLane(seed, p0)) / BLINK));
      return out;
    }
    const len = 4.6, i = Math.floor(t / len);
    if (rnd(seed, i, 12) > 0.85) return 1;
    return lid((t - inLane(seed, i * len + 0.2 + rnd(seed, i, 13) * (len - 3.8))) / BLINK);
  }
  // Eye shapes (the user, after Grok Bot: plain capsule eyes that keep changing shape, like the lenses
  // of a Spider-Man or Deadpool mask). Each eye is its capsule with two lids cut into it: `top` and
  // `bot` lower the top lid and raise the bottom one (fractions of its height), `tilt` slants the top
  // lid down toward the nose (focused) or away from it (pleading), `arc` bows the bottom lid up into
  // a happy arch, and `wx`, `hy` stretch the capsule. Each eye gets its own: [left eye, right eye].
  const E = (top = 0, tilt = 0, bot = 0, arc = 0, wx = 1, hy = 1) => ({ top, tilt, bot, arc, wx, hy });
  const PLAIN = E(), BOTH = (e) => [e, e];
  const FACES = {
    plain: BOTH(PLAIN),
    focus: BOTH(E(0.28, 0.34, 0, 0, 1.3)),      // working: narrowed, brows down toward the nose
    think: BOTH(E(0, 0, 0, 0, 1.35, 0.42)),       // working: a squint
    curious: [E(0, 0, 0, 0, 1.15, 1.12), E(0.4, -0.22, 0, 0, 1.3)], // working: one eye wide, the other half shut
    peer: BOTH(E(0, 0, 0.34, 0, 1.35, 0.8)),          // watching: lower lids up, peering down at it
    happy: BOTH(E(0, 0, 0, 0.55, 1.6, 0.7)),       // just finished: ^ ^
    ask: BOTH(E(0.04, -0.24, 0, 0, 1.2, 1.12)),    // waiting on you: wide, brows up at the nose
  };
  const mixFace = (a, b, q) => a.map((x, i) => {
    const y = b[i], m = (u, v) => u + (v - u) * q;
    return E(m(x.top, y.top), m(x.tilt, y.tilt), m(x.bot, y.bot), m(x.arc, y.arc), m(x.wx, y.wx), m(x.hy, y.hy));
  });
  /** Working changes face at most turns, easing over 0.3 s as the head turns. */
  function workingFace(seed, i) {
    const r = rnd(seed, i, 20);
    if (r < 0.75) return FACES.plain;
    if (r < 0.79) return FACES.focus;
    if (r < 0.915) return FACES.think;
    return rnd(seed, i, 21) < 0.5 ? FACES.curious : [FACES.curious[1], FACES.curious[0]];
  }
  /** Watching (eyes down on a background task) mostly keeps plain eyes, now and then another face. */
  function watchingFace(seed, i) {
    const r = rnd(seed, i, 22);
    if (r < 0.8) return FACES.plain;
    if (r < 0.875) return FACES.peer;
    if (r < 0.935) return FACES.think;
    if (r < 0.99) return rnd(seed, i, 21) < 0.5 ? FACES.curious : [FACES.curious[1], FACES.curious[0]];
    return FACES.focus;
  }
  const CHEER = 1.6; // seconds of ^ ^ after finishing a turn
  const smoothstep = (u) => { const c = Math.max(0, Math.min(1, u)); return c * c * (3 - 2 * c); };
  const plushPress = (dt, dur) => {
    if (dt <= 0 || dt >= dur) return 0;
    const u = dt / dur;
    return Math.sin(Math.PI * Math.pow(u, 0.68)) * Math.pow(1 - u, 0.35);
  };

  /** {gaze: [yaw, pitch], lid, lean: [x, y], bob, rot, shear, face} at time t (seconds since 2001). */
  function pose(m, seed, t, f, k) {
    if (m !== "working" && m !== "watching") {
      return { gaze: REST, lid: 1, lean: [0, 0], bob: 0, rot: 0, shear: 0, face: m === "asking" ? FACES.ask : FACES.plain };
    }
    const s = m === "working" ? WORKING : WATCHING;
    const target = (i) => {
      if (m === "watching") return i % 2 ? [-14, -28] : [14, -26];
      let yaw = -38 + rnd(seed, i, 6) * 76, pitch = -30 + rnd(seed, i, 7) * 68;
      const r = Math.hypot(yaw, pitch);
      if (r > 40) { yaw *= 40 / r; pitch *= 40 / r; }
      return [yaw, pitch];
    };
    const [i, fr] = slot(s, seed, t);
    const a = safeGaze(f, k, ...target(i - 1)), b = safeGaze(f, k, ...target(i));
    const p = Math.min(1, Math.max(0, fr / s.turn)) - 1;
    const q = 1 + p * p * ((s.back + 1) * p + s.back);
    const ph = rnd(seed, 0, 9) * 6.28;
    const gaze = [
      a[0] + (b[0] - a[0]) * q + (3.5 * Math.sin(t * 1.64 + ph) + 1.5 * Math.sin(t * 3.9 + ph * 2)) * s.drift,
      a[1] + (b[1] - a[1]) * q + (2.5 * Math.sin(t * 1.3 + ph * 3) + 1.2 * Math.sin(t * 3.2 + ph)) * s.drift,
    ];
    const pick = m === "watching" ? watchingFace : workingFace;
    const face = mixFace(pick(seed, i - 1), pick(seed, i), 1 - Math.pow(1 - Math.min(1, fr / (m === "watching" ? 0.5 : 0.3)), 3));
    const open = blink(m, seed, t);

    // Soft Breathing motion (the user picked S1 original speed × 0.75 softness, 2026-12-06;
    // identical math to Marks.swift).
    const isWatch = m === "watching";
    const watchScale = isWatch ? 0.55 : 1.0;
    const qBody = smoothstep((fr - 0.06) / 0.72);
    const bodyYaw = a[0] + (b[0] - a[0]) * qBody;
    const bodyPitch = a[1] + (b[1] - a[1]) * qBody;
    const turnDir = Math.max(-1, Math.min(1, (b[0] - a[0]) / 36));
    const turnMag = Math.min(1, Math.hypot(b[0] - a[0], b[1] - a[1]) / 34);

    const breath = 0.036 * (isWatch ? 0.7 : 1.0) * Math.sin(t * Math.PI + ph);
    const tSquish = 0.0525 * (0.5 + 0.5 * turnMag) * watchScale * plushPress(fr - 0.024, 0.72);
    const bSquish = (1 - open) * 0.027;
    const bob = breath + tSquish + bSquish;

    const fluidSway = 0.675 * (isWatch ? 0.55 : 1.0) * Math.cos(t * Math.PI + ph);
    const dyaw = bodyYaw - REST[0], dpitch = bodyPitch - REST[1];
    const shear = dyaw * 0.04875 * watchScale + turnDir * 1.5 * watchScale * plushPress(fr - 0.015, 0.72) + fluidSway;
    const rot = Math.max(-3.75, Math.min(3.75, dyaw * 0.0825 * watchScale)) + fluidSway * 0.3;

    return {
      face, gaze, lid: open,
      lean: [dyaw * 0.146, -dpitch * 0.100375],
      bob, rot, shear,
    };
  }
  // The three dots of bloub's `thinking` state: a smooth fluid droplet wave (0.88 s period).
  const DOT_X = [-55.7, -1.3, 53.2], DOT_R = 16.5, ZOOM = 1.35;

  // --- what each agent is doing ----------------------------------------------------------------
  // Motion is seeded by look (shape/face/color), the same key Swift seeds with, so one agent moves in
  // step everywhere it shows (and a hollow subagent moves in step with its parent). What a mark shows
  // (motion and badge) belongs to the agent itself: its conversation, else its board id. Two agents
  // whose looks hash alike (91 automatic looks) must never show each other's state (app-bugs#100).
  // Only a mark with no identity (a design page) falls back to its look. Hollow clones keep their
  // own `/h` entry under the look, so a parent and its subagent never stomp each other.
  const keyOf = (look) => `${look.shape}/${look.face}/${look.color}`;
  const idOf = (look) => look.conversation || look.id || look.name || "";
  const stateKeyOf = (look) => {
    if (look.hollow) return `${keyOf(look)}/h`;
    const id = idOf(look);
    return id ? `@${id}` : keyOf(look);
  };
  const EYE_SCALES = [1, 1.2, 1.35];
  const MOTION_RANK = { stopped: 0, still: 1, watching: 2, asking: 3, working: 4, speaking: 5 };
  const live = new Map(); // stateKey -> {m: motion, look, from: {[k]: pose} | null, at, cheer, settled, fixed}
  const now = () => Date.now() / 1000 - 978307200;
  const SETTLE = 0.45;
  const isActiveMotion = (m) => m === "working" || m === "watching" || m === "speaking";
  const settleSpan = (entry) => (entry.cheer ? CHEER + 0.4 : SETTLE);

  /** speaking, working, watching (a background task, or parked in a wait or an alarm), still or stopped, from a member's state and pose (AgentState). */
  function motionOf(member) {
    switch (member.state) {
      case "working": return member.pose === "speaking" ? "speaking" : "working";
      case "asking": return "asking";
      case "waiting": return member.pose === "watching" || member.pose === "parked" ? "watching" : "still";
      default: return member.state ? "stopped" : "still";
    }
  }

  function currentPose(seedKey, entry, f, k, t) {
    const seed = hash(seedKey);
    let p = pose(entry.m === "speaking" ? "still" : entry.m, seed, t, f, k);
    if (entry.fixed) p.face = FACES[entry.fixed];
    if (entry.cheer) {
      // just finished a turn: ^ ^ + soft double plush nod
      const c = t - entry.at;
      if (c < CHEER + 0.4) p.face = mixFace(FACES.happy, p.face, Math.max(0, (c - CHEER) / 0.4));
      if (c >= 0 && c < CHEER) {
        const nod1 = plushPress(c, 0.62), nod2 = plushPress(c - 0.52, 0.68);
        const rot = Math.sin(c * 4.6) * Math.exp(-c * 1.4) * 4.875;
        p = {
          gaze: p.gaze, lid: p.lid, face: p.face,
          lean: [p.lean[0], p.lean[1] - (nod1 * 3.75 + nod2 * 2.625)],
          bob: p.bob + (nod1 * 0.0825 + nod2 * 0.06375),
          rot: p.rot + rot,
          shear: p.shear + rot * 0.4,
        };
      }
    }
    const from = entry.from ? (entry.from[k] || entry.from[1]) : null;
    const q = (t - entry.at) / SETTLE;
    if (from && q < 1) {
      const e = 1 - Math.pow(1 - Math.max(0, q), 3), mix = (x, y) => x + (y - x) * e;
      p = { gaze: [mix(from.gaze[0], p.gaze[0]), mix(from.gaze[1], p.gaze[1])], lid: mix(from.lid, p.lid),
            lean: [mix(from.lean[0], p.lean[0]), mix(from.lean[1], p.lean[1])], bob: mix(from.bob, p.bob),
            rot: mix(from.rot || 0, p.rot || 0), shear: mix(from.shear || 0, p.shear || 0),
            face: mixFace(from.face, p.face, e) };
    }
    return p;
  }

  function computeFrame(look, size, t, sk, tier) {
    const resolvedTier = normalizeTier(tier);
    const key = keyOf(look);
    const entry = live.get(sk || stateKeyOf(look)) || { m: "still", at: -10, settled: true };
    if (entry.m === "speaking") {
      const dots = DOT_X.map((x, i) => {
        const phase = (t / 0.88) * Math.PI * 2 - i * 1.05;
        const wave = 0.5 + 0.5 * Math.sin(phase);
        const smoothW = wave * wave * (3 - 2 * wave);
        const cy = r1(12 - 25.9 * smoothW);
        const sy = 1 + 0.105 * 0.72 * Math.cos(phase);
        const sx = Math.pow(1 / sy, 0.85);
        const baseR = DOT_R * ZOOM * (1 + 0.07 * smoothW);
        return { cx: r1(x * ZOOM), cy, rx: r1(baseR * sx), ry: r1(baseR * sy) };
      });
      return { mode: "dots", color: look.color, dots, tier: resolvedTier };
    }
    const f = frame(look.shape, look.face), k = eyeScale(size);
    const p = currentPose(key, entry, f, k, t);
    let tr = "";
    if (p.lean[0] || p.lean[1]) tr += `translate(${r1(p.lean[0])} ${r1(p.lean[1])})`;
    if (p.bob || p.rot || p.shear) {
      let bodyTr = "translate(0 100)";
      if (p.rot) bodyTr += ` rotate(${p.rot.toFixed(2)})`;
      if (p.shear) bodyTr += ` skewX(${p.shear.toFixed(2)})`;
      if (p.bob) {
        const sy = Math.max(0.78, Math.min(1.16, 1 - p.bob));
        const sx = Math.pow(1 / sy, 0.9);
        bodyTr += ` scale(${sx.toFixed(4)} ${sy.toFixed(4)})`;
      }
      bodyTr += " translate(0 -100)";
      tr += `${tr ? " " : ""}${bodyTr}`;
    }
    const placed = placeEyes(f, k, p.gaze[0], p.gaze[1], 0.06 + 0.94 * p.lid);
    const eyeDs = placed.map((e, i) => eyePath(e, placed[1 - i] || e, p.face[i] || PLAIN));
    // Archived (stopped) agents keep their full color and open idle eyes, with a green check badge.
    const fill = look.color;
    // A subagent is its parent hollowed out: a tint of the color inside, the color as outline and eyes.
    const stroke = look.hollow ? r1((HALF * 2 * 1.5) / size) : 0;
    return { mode: "face", shape: look.shape, d: f.d, fill, tr, eyeDs, stroke, size, tier: resolvedTier };
  }

  function renderFrameHtml(fr) {
    if (fr.mode === "dots") {
      if (fr.tier === "flat") {
        return fr.dots.map((d) => `<ellipse class="bloub-dot" cx="${d.cx}" cy="${d.cy}" rx="${d.rx}" ry="${d.ry}" fill="${fr.color}" data-color="${fr.color}"/>`).join("");
      }
      const gid = ensureDotGrad(normalizeHex(fr.color), fr.tier);
      return fr.dots.map((d) => `<ellipse class="bloub-dot" cx="${d.cx}" cy="${d.cy}" rx="${d.rx}" ry="${d.ry}" fill="url(#${gid})" data-color="${fr.color}"/>`).join("");
    }
    const eyes = fr.eyeDs.map((d) => `<path class="bloub-eye" d="${d}" fill="${fr.stroke ? fr.fill : "#fff"}"/>`).join("");
    if (fr.stroke) {
      const body = `fill="${fr.fill}" data-color="${fr.fill}" style="fill:color-mix(in srgb, ${fr.fill} 22%, var(--bloub-under, var(--paper)))" stroke="${fr.fill}" stroke-width="${fr.stroke}"`;
      return `<g class="bloub-body"${fr.tr ? ` transform="${fr.tr}"` : ""}><path class="bloub-bg" d="${fr.d}" ${body}/>${eyes}</g>`;
    }
    if (fr.tier === "flat") {
      return `<g class="bloub-body"${fr.tr ? ` transform="${fr.tr}"` : ""}><path class="bloub-bg" d="${fr.d}" fill="${fr.fill}" data-color="${fr.fill}"/>${eyes}</g>`;
    }
    const hex6 = normalizeHex(fr.fill);
    const bgId = ensureBodyGrad(hex6, fr.tier);
    const ssId = ensureSssGrad(hex6, fr.tier);
    const st = shadeStops(hex6, fr.tier, isDarkTheme());
    const hlId = ensureHlGrad(fr.tier, st.L);
    const anc = HIGHLIGHT_ANCHOR[fr.shape] || HIGHLIGHT_ANCHOR.cercle;
    const rx = r1(24 * anc.sx), ry = r1(12.2 * anc.sy);
    const dew2 = fr.tier === "page"
      ? `<circle class="bloub-dew2" cx="${r1(anc.x - 21 * anc.sx)}" cy="${r1(anc.y + 24 * anc.sy)}" r="${r1(7.8 * anc.sx)}" fill="url(#${hlId})" opacity="0.88"/>`
      : "";
    const cpId = `bc${++clipUid}`;
    return `<defs><clipPath id="${cpId}"><path d="${fr.d}"/></clipPath></defs>` +
      `<g class="bloub-body"${fr.tr ? ` transform="${fr.tr}"` : ""}>` +
      `<path class="bloub-bg" d="${fr.d}" fill="url(#${bgId})" data-color="${fr.fill}"/>` +
      `<g class="bloub-gummy" clip-path="url(#${cpId})">` +
      `<path d="${fr.d}" fill="url(#${ssId})"/>` +
      `<ellipse class="bloub-dew" cx="${anc.x}" cy="${anc.y}" rx="${rx}" ry="${ry}" transform="rotate(${anc.rot} ${anc.x} ${anc.y})" fill="url(#${hlId})"/>` +
      `${dew2}</g>${eyes}</g>`;
  }

  function updateSvg(el, fr) {
    if (fr.mode === "dots") {
      const kids = el.children;
      if (kids.length === fr.dots.length && kids[0] && kids[0].localName === "ellipse") {
        for (let i = 0; i < fr.dots.length; i += 1) {
          const d = fr.dots[i], c = kids[i];
          c.setAttribute("cy", String(d.cy));
          c.setAttribute("rx", String(d.rx));
          c.setAttribute("ry", String(d.ry));
        }
        return;
      }
      el.innerHTML = renderFrameHtml(fr);
      return;
    }
    const g = el.lastElementChild;
    const eyeOffset = fr.stroke || fr.tier === "flat" ? 1 : 2;
    const bg = g && g.firstElementChild;
    if (g && g.localName === "g" && g.children.length === fr.eyeDs.length + eyeOffset && bg && (bg.dataset.color || bg.getAttribute("fill")) === fr.fill) {
      if (fr.tr) g.setAttribute("transform", fr.tr);
      else if (g.hasAttribute("transform")) g.removeAttribute("transform");
      for (let i = 0; i < fr.eyeDs.length; i += 1) {
        g.children[i + eyeOffset].setAttribute("d", fr.eyeDs[i]);
      }
      return;
    }
    el.innerHTML = renderFrameHtml(fr);
  }

  /** One eye's outline: its capsule, stretched by `x.wx` and `x.hy`, with the lids of `x` cut in (eye-local y runs
   *  along its height), then placed by its matrix. `other` tells which side the nose is on. */
  function eyePath([a, b, c, d, tx, ty, w0, h0], other, x) {
    const w = w0 * x.wx, h = h0 * x.hy, r = Math.min(w, h) / 2;
    const nose = Math.sign(a || 1) * (other[4] > tx ? 1 : -1); // local +x toward the other eye: 1
    const pts = [];
    const corners = [[w / 2 - r, h / 2 - r, 0], [-(w / 2 - r), h / 2 - r, 90], [-(w / 2 - r), -(h / 2 - r), 180], [w / 2 - r, -(h / 2 - r), 270]];
    for (const [cx, cy, a0] of corners) {
      for (let j = 0; j <= 8; j++) { const t = ((a0 + j * 90 / 8) * Math.PI) / 180; pts.push([cx + r * Math.cos(t), cy + r * Math.sin(t)]); }
    }
    const min = h * 0.07;
    let dpath = "";
    pts.forEach(([px, py], i) => {
      const u = Math.max(-1, Math.min(1, px / (w / 2)));
      let top = -h / 2 + h * (x.top + x.tilt * nose * u);
      let bot = h / 2 - h * (x.bot + x.arc * (1 - u * u));
      if (bot - top < min) { const m = (top + bot) / 2; top = m - min / 2; bot = m + min / 2; }
      const y = Math.max(top, Math.min(bot, py));
      dpath += `${i ? "L" : "M"}${r1(a * px + c * y + tx)} ${r1(b * px + d * y + ty)}`;
    });
    return dpath + "Z";
  }

  /** `look`: {shape, face, color} and whose mark it is (conversation, id or name, as the app sent the
   *  member). Without a shape (or the tables), a plain disc in the color. */
  function svg(look, size, opts) {
    const color = look.color || "#8E8E93";
    const tier = normalizeTier(opts && opts.tier);
    const box = `width="${size}" height="${size}" viewBox="${-HALF} ${-HALF} ${HALF * 2} ${HALF * 2}" overflow="visible" aria-hidden="true"`;
    if (!data || !look.shape) {
      if (look.hollow) {
        return `<svg class="bloub" ${box} data-hollow="1"><circle r="100" style="fill:color-mix(in srgb, ${color} 22%, var(--bloub-under, var(--paper)))" stroke="${color}" stroke-width="${r1((HALF * 2 * 1.5) / size)}"/></svg>`;
      }
      if (tier === "flat") {
        return `<svg class="bloub" ${box} data-tier="flat"><circle r="100" fill="${color}" data-color="${color}"/></svg>`;
      }
      const bgId = ensureBodyGrad(normalizeHex(color), tier);
      return `<svg class="bloub" ${box} data-tier="${tier}"><circle r="100" fill="url(#${bgId})" data-color="${color}"/></svg>`;
    }
    // A hollow mark (a subagent) shares its parent's look, so the two move in step, and carries no badge.
    const l = { shape: look.shape, face: look.face, color, hollow: !!look.hollow }, key = keyOf(l);
    const sk = stateKeyOf(Object.assign({}, look, l));
    const attr = (v) => String(v).replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;");
    const badgeHtml = l.hollow || (opts && opts.badge === false)
      ? ""
      : `<span class="bloub-badge" data-bb="${attr(sk)}" data-size="${size}">${badge(sk, size)}</span>`;
    return `<span class="bloub-mark" style="width:${size}px;height:${size}px">` +
      `<svg class="bloub" ${box} data-bk="${key}" data-sk="${attr(sk)}" data-size="${size}" data-tier="${tier}"${l.hollow ? ' data-hollow="1"' : ""}>${renderFrameHtml(computeFrame(l, size, now(), sk, tier))}</svg>` +
      `${badgeHtml}</span>`;
  }

  // The corner badge is part of the mark, as in the native rows: an orange dot while it waits on
  // you, a small spinner while it works or speaks, and a green checkmark when archived.
  function badge(key, size) {
    const m = (live.get(key) || {}).m;
    if (m === "asking") {
      const d = Math.max(8, size * 0.32), o = r1(-size * 0.06);
      return `<i class="bloub-ask" style="width:${r1(d)}px;height:${r1(d)}px;right:${o}px;top:${o}px"></i>`;
    }
    if (m === "working" || m === "speaking") {
      const d = Math.max(11, size * 0.5), o = r1(-size * 0.14);
      return `<i class="bloub-spin" style="width:${r1(d)}px;height:${r1(d)}px;right:${o}px;top:${o}px">` +
        `<span class="spinner" style="width:${r1(d - 2)}px;height:${r1(d - 2)}px"></span></i>`;
    }
    if (m === "stopped") {
      const d = Math.max(11, size * 0.5), g = d - 2, o = r1(-size * 0.14), ic = r1(g * 0.72);
      return `<i class="bloub-done" style="width:${r1(d)}px;height:${r1(d)}px;right:${o}px;top:${o}px">` +
        `<span class="bloub-done-dot" style="width:${r1(g)}px;height:${r1(g)}px">` +
        `<svg width="${ic}" height="${ic}" viewBox="0 0 12 12" fill="none" aria-hidden="true">` +
        `<path d="M2.6 6.2L5.0 8.6L9.5 3.6" stroke="#fff" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"/></svg></span></i>`;
    }
    return "";
  }

  // One loop at 30 fps redraws only onscreen marks of agents that move or are settling; still,
  // offscreen, and hidden-host marks are left alone. It stops when nothing visible moves.
  let timer = 0;
  let rafId = 0;
  let paused = false;
  const visible = new Set();
  let observed = new WeakSet();
  const io = typeof IntersectionObserver !== "undefined" ? new IntersectionObserver((entries) => {
    let becameVisible = false;
    for (const entry of entries) {
      const el = entry.target;
      const mark = el.parentElement;
      if (entry.isIntersecting) {
        visible.add(el);
        if (mark && mark.classList.contains("bloub-offscreen")) mark.classList.remove("bloub-offscreen");
        becameVisible = true;
      } else {
        visible.delete(el);
        if (mark && mark.classList.contains("bloub-mark")) mark.classList.add("bloub-offscreen");
      }
    }
    if (becameVisible && !paused && !document.hidden) wake();
  }, { rootMargin: "64px 0px" }) : null;

  function stopLoop() {
    if (timer) { clearTimeout(timer); timer = 0; }
    if (rafId) { cancelAnimationFrame(rafId); rafId = 0; }
  }
  function tick() {
    rafId = 0;
    timer = 0;
    if (paused || document.hidden) return;
    const t = now();
    const keys = new Set();
    const finalizing = new Set();
    let keepRunning = false;
    for (const [lk, e] of live) {
      if (isActiveMotion(e.m) || t - e.at < settleSpan(e)) {
        keys.add(lk);
        keepRunning = true;
      } else if (!e.settled) {
        keys.add(lk);
        finalizing.add(lk);
      }
    }
    if (!keys.size) return;
    if (visible.size) {
      for (const el of visible) if (!el.isConnected) visible.delete(el);
    }
    const all = document.querySelectorAll("svg.bloub[data-sk]");
    if (!all.length) {
      for (const lk of finalizing) { const e = live.get(lk); if (e) e.settled = true; }
      return;
    }
    const frameCache = new Map();
    let updated = 0;
    for (const el of all) {
      if (io && !observed.has(el)) {
        observed.add(el);
        io.observe(el);
      }
      const lk = el.dataset.sk;
      if (!keys.has(lk)) continue;
      const isFinal = finalizing.has(lk);
      if (!isFinal && io && !visible.has(el)) continue;
      const size = +el.dataset.size;
      const tier = normalizeTier(el.dataset.tier);
      const ck = `${lk}\0${size}\0${tier}`;
      let fr = frameCache.get(ck);
      if (!fr) {
        const [shape, face, ...rest] = el.dataset.bk.split("/");
        fr = computeFrame({ shape, face, color: rest.join("/"), hollow: !!el.dataset.hollow }, size, t, lk, tier);
        frameCache.set(ck, fr);
      }
      updateSvg(el, fr);
      if (!isFinal) updated += 1;
    }
    for (const lk of finalizing) { const e = live.get(lk); if (e) e.settled = true; }
    if (keepRunning && updated > 0 && !paused && !document.hidden) {
      timer = setTimeout(() => { timer = 0; rafId = requestAnimationFrame(tick); }, 1000 / 30 - 4);
    }
  }
  function wake() {
    if (paused || document.hidden || timer || rafId || !live.size) return;
    timer = setTimeout(() => { timer = 0; rafId = requestAnimationFrame(tick); }, 0);
  }
  function reset() {
    live.clear();
    stopLoop();
    if (io) io.disconnect();
    visible.clear();
    observed = new WeakSet();
  }
  function setPaused(p) {
    const next = Boolean(p);
    if (paused === next) return;
    paused = next;
    if (paused) stopLoop();
    else wake();
  }
  if (typeof document !== "undefined" && document.addEventListener) {
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) stopLoop();
      else if (!paused) wake();
    });
  }

  /** Every member the page knows, as the app sends them ({conversation | id | name, shape, face, color,
   *  state, pose}): what each one's mark shows. A mark whose agent left the list rests. */
  function setMembers(members) {
    const t = now();
    // One entry per agent; the same agent listed twice (the page's own look and its member row)
    // keeps the livelier state. Collapse before mutating `live`, so a batch never thrashes a mark
    // through two states in one call.
    const batch = new Map();
    for (const m of members || []) {
      if (!m || !m.shape) continue;
      const look = { shape: m.shape, face: m.face, color: m.color };
      const sk = stateKeyOf(Object.assign({}, m, { hollow: !!m.hollow }));
      const mo = motionOf(m);
      const prev = batch.get(sk);
      if (prev && (MOTION_RANK[mo] ?? 0) <= (MOTION_RANK[prev.mo] ?? 0)) continue;
      batch.set(sk, { look, hollow: !!m.hollow, mo });
    }
    for (const [sk, e] of live) {
      if (!batch.has(sk) && !e.fixed && e.look && e.m !== "still") batch.set(sk, { look: e.look, hollow: sk.endsWith("/h"), mo: "still", gone: true });
    }
    for (const [sk, { look, hollow, mo, gone }] of batch) {
      const old = live.get(sk);
      if (old && old.m === mo) continue;
      const key = keyOf(look);
      let from = null;
      if (old) {
        const f = frame(look.shape, look.face);
        if (old.m === "speaking") {
          const rest = pose("still", 0, t, f, 1);
          from = { 1: rest, 1.2: rest, 1.35: rest };
        } else {
          // Capture the starting pose at every eye scale: `safeGaze` clamps larger eyes (`k > 1`)
          // asymmetrically toward top-right, so reusing `k = 1` jumped the eyes down-left on transitions.
          from = {};
          for (const k of EYE_SCALES) from[k] = currentPose(key, old, f, k, t);
        }
      }
      const cheer = !gone && !!old && (old.m === "working" || old.m === "speaking") && (mo === "still" || mo === "asking");
      live.set(sk, { m: mo, look, from, at: old ? t : -10, cheer, settled: false });
      if (!hollow) {
        for (const el of document.querySelectorAll(".bloub-badge[data-bb]")) {
          if (el.dataset.bb === sk) el.innerHTML = badge(sk, +el.dataset.size);
        }
      }
      if (mo === "stopped" || (old && old.m === "stopped")) {
        // a still mark changes look: redraw it once
        for (const el of document.querySelectorAll("svg.bloub[data-sk]")) {
          if (el.dataset.sk === sk) {
            updateSvg(el, computeFrame(Object.assign({ hollow }, look), +el.dataset.size, t, sk, el.dataset.tier));
          }
        }
      }
    }
    wake();
  }

  /** For the design page: hold a mark on one eye shape. */
  function _hold(look, name) { live.set(stateKeyOf(look), { m: "still", at: -10, settled: true, fixed: name }); }
  window.Bloub = { svg, setMembers, reset, setPaused, wake, _hold, _faces: Object.keys(FACES), _placeEyes: placeEyes, _frame: frame, _fits: fits, _shiftOf: shiftOf, _safeGaze: safeGaze, _rawEyes: rawEyes };
})();
