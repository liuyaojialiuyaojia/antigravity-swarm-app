// Pure helpers: names, channels, mentions, engine/model spellings, plain-text helpers.

export const RESERVED = new Set(["user", "all", "agentix", "system"]);

export function slug(text: string): string {
  const s = text.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 24).replace(/-+$/, "");
  return s;
}

/** `base`, or base-2, base-3 … when taken. */
export function uniqueName(base: string, taken: (name: string) => boolean): string {
  let name = slug(base) || "agent";
  if (!/^[a-z0-9]/.test(name)) name = "a" + name;
  if (!taken(name) && !RESERVED.has(name)) return name;
  for (let i = 2; ; i++) {
    const candidate = `${name.slice(0, 24 - String(i).length - 1)}-${i}`;
    if (!taken(candidate)) return candidate;
  }
}

/** A channel's id (letters, digits, - _ .), or null. Channels are flat; a leading / or # is ignored. */
export function channelOf(text: string): string | null {
  const s = text.trim().replace(/^[/#]/, "");
  return /^[A-Za-z0-9][A-Za-z0-9_.-]{0,39}$/.test(s) ? s : null;
}

/** The names a post calls on: @name not glued to a word, an address or a path before it. */
export function mentions(text: string): string[] {
  const out: string[] = [];
  for (const m of text.matchAll(/(^|[^A-Za-z0-9_./@-])@([a-z0-9][a-z0-9_-]*)/g)) {
    const name = m[2].replace(/[-_]+$/, "");
    if (!out.includes(name)) out.push(name);
  }
  return out;
}

export interface EngineInfo { models: string[]; default: string }
export interface Model { engine: string; model: string }

/** "model", "engine/model" or "engine" against the caller's own engine. */
export function parseModel(input: string | undefined, own: Model | null, engines: Record<string, EngineInfo>): Model | string {
  const text = (input ?? "").trim();
  if (!text) return own ?? "model is required: write engine/model";
  if (text in engines) return { engine: text, model: engines[text].default };
  const slash = text.indexOf("/");
  if (slash > 0) {
    const engine = text.slice(0, slash), model = text.slice(slash + 1);
    if (!(engine in engines)) return `unknown engine "${engine}"`;
    if (!engines[engine].models.includes(model)) return `engine ${engine} has no model "${model}"`;
    return { engine, model };
  }
  if (!own) return "model needs an engine: write engine/model";
  if (!(own.engine in engines) || !engines[own.engine].models.includes(text)) return `engine ${own.engine} has no model "${text}"`;
  return { engine: own.engine, model: text };
}

/** Two engines belong to the same family when they share transcripts on disk and can resume in place:
 *  the accounts of one engine (`claude-code` / `claude-code-2`, `antigravity` / `antigravity-2`).
 *  Switching within a family keeps the agent's conversation; across families it gets a new one. */
export function sameEngineFamily(a: string, b: string): boolean {
  if (a === b) return true;
  const family = (e: string) => {
    if (e === "claude-code" || e.startsWith("claude-code-")) return "claude-code";
    if (e === "antigravity" || e.startsWith("antigravity-")) return "antigravity";
    return e;
  };
  return family(a) === family(b);
}

export function cut(text: string, limit: number): string {
  const flat = text.replace(/\s+/g, " ").trim();
  return flat.length <= limit ? flat : `${flat.slice(0, limit)} … (cut, ${text.length} characters in full)`;
}

export function stamp(ts: number): string {
  return new Date(ts + 8 * 3600_000).toISOString().slice(0, 16).replace("T", " ");
}

/** `find`'s answer, asked again after each of `delays` (ms) while it has none. */
export async function retried<T>(find: () => Promise<T | undefined>, delays: number[], sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))): Promise<T | undefined> {
  let found = await find();
  for (const ms of delays) {
    if (found) break;
    await sleep(ms);
    found = await find();
  }
  return found;
}
