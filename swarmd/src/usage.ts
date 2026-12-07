// Settings > Usage across every online machine: merges each machine's Claude and Antigravity
// accounts so a healthy OAuth login wins over a setup-token 429, keeps accounts from machines
// that are asleep (last valid snapshot, up to 24 h), and caches the merged response in Hub
// so multiple Apple devices do not hammer /api/oauth/usage (2026-12-04, usage-429).

export interface UsageLimit {
  id: string;
  title: string;
  remaining: number;
  reset?: number | null;
  key: boolean;
}

export interface UsageAccount {
  name: string;
  /** Which engine the account belongs to; older runners send neither this nor `email`. */
  kind?: "claude" | "antigravity" | string | null;
  email?: string | null;
  plan?: string | null;
  limits: UsageLimit[];
  note?: string | null;
  error?: string | null;
  updated?: number;
  stale?: boolean;
}

export interface UsagePayload {
  accounts: UsageAccount[];
}

export interface StoredUsageAccount {
  account: UsageAccount;
  savedAt: number;
}

export interface StoredUsage {
  at: number;
  accounts: Record<string, StoredUsageAccount>;
}

export const USAGE_CACHE_MS = 60_000;
export const USAGE_STALE_MAX_MS = 24 * 60 * 60 * 1000;

/** The legacy key of the single Antigravity account, from runners before it had accounts. */
export const LEGACY_ANTIGRAVITY = "antigravity";

export function isAntigravity(a: UsageAccount): boolean {
  if (a.kind) return a.kind === "antigravity";
  return (a.name || "").trim().toLowerCase().startsWith("antigravity");
}

function isAntigravityKey(key: string): boolean {
  return key === LEGACY_ANTIGRAVITY || key.startsWith(`${LEGACY_ANTIGRAVITY}:`);
}

/** One key per real account, so two Antigravity (or two Claude) logins never fold into one another.
 * Every machine reports the same account under the same key, which is how a sleeping machine's
 * snapshot is recognized and how a healthy login wins over another machine's rate-limited one. */
export function accountKey(a: UsageAccount): string {
  const name = (a.name || "").trim().toLowerCase();
  const email = (a.email || "").trim().toLowerCase();
  if (isAntigravity(a)) {
    return email ? `${LEGACY_ANTIGRAVITY}:${email}` : LEGACY_ANTIGRAVITY;
  }
  if (email) return `claude:${email}`;
  const note = (a.note || "").trim().toLowerCase();
  if (note.includes("@")) return `claude:${note}`;
  return `other:${name}`;
}

function hasLimits(a: UsageAccount | undefined): boolean {
  return Boolean(a && Array.isArray(a.limits) && a.limits.length > 0 && !a.error);
}

function rank(a: UsageAccount): number {
  if (hasLimits(a) && !a.stale) return 3;
  if (hasLimits(a)) return 2;
  if (!a.error) return 1;
  return 0;
}

function isUnsignedPlaceholder(a: UsageAccount): boolean {
  return !((a.note || "").trim()) && a.error === "Claude Code is not signed in";
}

function isTransientError(error: string | null | undefined): boolean {
  if (!error) return false;
  return /\b(429|5\d\d)\b|unreachable|unavailable/i.test(error);
}

function pickBetter(key: string, current: UsageAccount, candidate: UsageAccount): UsageAccount {
  const diff = rank(candidate) - rank(current);
  if (diff !== 0) return diff > 0 ? candidate : current;
  if (!isAntigravityKey(key)) {
    const curPlan = Boolean(current.plan);
    const candPlan = Boolean(candidate.plan);
    if (candPlan !== curPlan) return candPlan ? candidate : current;
    if ((candidate.updated ?? 0) > (current.updated ?? 0)) return candidate;
  } else if (!current.plan && candidate.plan) {
    return candidate;
  }
  return current;
}

function stripError(a: UsageAccount): UsageAccount {
  const { error: _ignored, ...rest } = a;
  return rest;
}

/** Merge `/v1/usage` answers from online runners (in `liveRunners` order) with persisted snapshots. */
export function mergeUsage(
  answers: [string, Record<string, any>][],
  previous: StoredUsage | undefined,
  nowMs = Date.now(),
): { payload: UsagePayload; stored: StoredUsage } {
  const seen = new Map<string, UsageAccount>();

  for (const [, body] of answers) {
    const list = Array.isArray(body.accounts) ? (body.accounts as UsageAccount[]) : [];
    for (const acc of list) {
      if (!acc || typeof acc.name !== "string") continue;
      const key = accountKey(acc);
      const cur = seen.get(key);
      seen.set(key, cur ? pickBetter(key, cur, acc) : acc);
    }
  }

  // Re-key persisted snapshots with the current accountKey so snapshots saved under an older
  // keying scheme collapse into the same entry instead of leaking as stale duplicates.
  const prevByKey: Record<string, StoredUsageAccount> = {};
  for (const entry of Object.values(previous?.accounts ?? {})) {
    if (!entry?.account || nowMs - entry.savedAt > USAGE_STALE_MAX_MS || !hasLimits(entry.account)) continue;
    const key = accountKey(entry.account);
    const existing = prevByKey[key];
    if (!existing || entry.savedAt > existing.savedAt) prevByKey[key] = entry;
  }

  const hasRealClaude = [...seen.entries()].some(([k, a]) => !isAntigravityKey(k) && !isUnsignedPlaceholder(a))
    || Object.keys(prevByKey).some((k) => !isAntigravityKey(k));
  if (hasRealClaude) {
    for (const [k, a] of [...seen.entries()]) {
      if (isUnsignedPlaceholder(a)) seen.delete(k);
    }
  }
  // A runner before the second Antigravity account reports one nameless "Antigravity": that is always
  // the default account, which a runner that names them reports as `antigravity:<email>`. Drop the
  // nameless one wherever it comes from, live or stored, so the app shows one section per real account
  // while the machines are being updated one by one.
  const namedAntigravity = [...seen.keys()].some((k) => k.startsWith(`${LEGACY_ANTIGRAVITY}:`))
    || Object.keys(prevByKey).some((k) => k.startsWith(`${LEGACY_ANTIGRAVITY}:`));
  if (namedAntigravity) {
    seen.delete(LEGACY_ANTIGRAVITY);
    delete prevByKey[LEGACY_ANTIGRAVITY];
  }

  const nextStoredAccounts: Record<string, StoredUsageAccount> = { ...prevByKey };

  const merged = new Map<string, UsageAccount>();
  for (const [key, acc] of seen.entries()) {
    const prev = nextStoredAccounts[key];
    if (hasLimits(acc)) {
      const normalized: UsageAccount = {
        ...stripError(acc),
        plan: acc.plan ?? prev?.account.plan ?? null,
      };
      merged.set(key, normalized);
      nextStoredAccounts[key] = { account: normalized, savedAt: nowMs };
    } else if (prev && isTransientError(acc.error)) {
      merged.set(key, { ...stripError(prev.account), stale: true });
    } else {
      merged.set(key, acc);
    }
  }

  for (const [key, entry] of Object.entries(nextStoredAccounts)) {
    if (!merged.has(key)) {
      merged.set(key, { ...stripError(entry.account), stale: true });
    }
  }

  const accounts = [...merged.entries()]
    .sort(([ka, a], [kb, b]) => {
      const aa = isAntigravityKey(ka);
      const ab = isAntigravityKey(kb);
      if (aa !== ab) return aa ? 1 : -1;  // every Claude account first, then the Antigravity ones
      return a.name.localeCompare(b.name);
    })
    .map(([, a]) => a);

  const stored: StoredUsage = { at: nowMs, accounts: nextStoredAccounts };
  return { payload: { accounts }, stored };
}
