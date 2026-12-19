/**
 * The board's per-user flags in `onboarding_checklist` (`PATCH
 * /api/auth/onboarding/flag/<flag>`): a Hide (`start_hidden_<key>`, dated, or
 * `true` from before hides were dated) and a first showing
 * (`start_seen_<key>`). `board.ts` reads them as `BandFacts.hidden` / `seen`.
 */

/** The flag that keeps a thing hidden for this user. */
export function hiddenFlag(dismissKey: string): string {
  return `start_hidden_${dismissKey}`;
}

/** The flag that dates a thing's first showing. */
export function seenFlag(key: string): string {
  return `start_seen_${key}`;
}

function dated(value: unknown): number | null {
  if (typeof value !== "string") return null;
  const at = Date.parse(value);
  return Number.isNaN(at) ? null : at;
}

/** The dismiss keys a user's `onboarding_checklist` holds as hidden, each with when. */
export function hiddenKeys(checklist: Record<string, unknown> | null | undefined): Map<string, number | null> {
  const keys = new Map<string, number | null>();
  for (const [flag, value] of Object.entries(checklist ?? {})) {
    if (!flag.startsWith("start_hidden_") || (value !== true && dated(value) === null)) continue;
    keys.set(flag.slice("start_hidden_".length), dated(value));
  }
  return keys;
}

/** The keys the band dated a first showing of. */
export function seenKeys(checklist: Record<string, unknown> | null | undefined): Map<string, number> {
  const keys = new Map<string, number>();
  for (const [flag, value] of Object.entries(checklist ?? {})) {
    const at = dated(value);
    if (flag.startsWith("start_seen_") && at !== null) keys.set(flag.slice("start_seen_".length), at);
  }
  return keys;
}
