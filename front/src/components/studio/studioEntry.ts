import { START_PATH } from "./agentRoutes";

/**
 * Where a visit to the start page (`/app`) came from, for the funnel
 * `studio_entry(from)` → `post_session_created`
 * (`entry_from`). A whitelist: any other `from` value is ignored, so a typed
 * or stale URL cannot invent a source.
 */
export const STUDIO_ENTRY_SOURCES = ["home", "welcome"] as const;

export type StudioEntrySource = (typeof STUDIO_ENTRY_SOURCES)[number];

export function parseStudioEntry(raw: string | null | undefined): StudioEntrySource | null {
  return (STUDIO_ENTRY_SOURCES as readonly string[]).includes(raw ?? "") ? (raw as StudioEntrySource) : null;
}

/** The longest `?prompt=` the composer is seeded with; the rest is cut. */
export const STUDIO_PROMPT_MAX = 500;

/**
 * `?prompt=` — text a link puts in the composer on arrival (a Profile Audit
 * fix's action), never sent by itself. Blank → none.
 */
export function parseStudioPrompt(raw: string | null | undefined): string | null {
  const text = (raw ?? "").trim().slice(0, STUDIO_PROMPT_MAX).trim();
  return text || null;
}

export function studioEntryHref(from: StudioEntrySource, prompt?: string | null): string {
  const params = new URLSearchParams({ from });
  if (prompt) params.set("prompt", prompt);
  return `${START_PATH}?${params.toString()}`;
}
