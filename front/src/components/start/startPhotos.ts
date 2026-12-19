import type { LibraryPick } from "@/components/chat/attachments/useChatAttachments";

/**
 * Library files handed to Home's composer (the Media page's "Create post in AI
 * Studio"): stashed in this tab before the move to `/app`, taken once there
 * and attached as the chat's From library picker does — never re-uploaded.
 * sessionStorage, this tab only; ten minutes old, dropped unread.
 */
const KEY = "postory.startPhotos";
const MAX_AGE_MS = 10 * 60 * 1000;

export function stashStartPhotos(picks: LibraryPick[]): void {
  try {
    const items = picks.map(({ id, file_name, url, media_type, duration_seconds }) => ({ id, file_name, url, media_type, duration_seconds }));
    if (items.length) window.sessionStorage.setItem(KEY, JSON.stringify({ items, at: Date.now() }));
    else window.sessionStorage.removeItem(KEY);
  } catch {
    // Storage off (private mode, quota): Home opens with an empty composer.
  }
}

function isPick(value: unknown): value is LibraryPick {
  if (!value || typeof value !== "object") return false;
  const { id, file_name, url } = value as Record<string, unknown>;
  return typeof id === "string" && typeof file_name === "string" && typeof url === "string";
}

/** The stashed files, once: reading them removes them; none when absent or stale. */
export function takeStartPhotos(now: number = Date.now()): LibraryPick[] {
  try {
    const raw = window.sessionStorage.getItem(KEY);
    window.sessionStorage.removeItem(KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object") return [];
    const { items, at } = parsed as { items?: unknown; at?: unknown };
    if (!Array.isArray(items) || typeof at !== "number" || now - at > MAX_AGE_MS) return [];
    return items.filter(isPick);
  } catch {
    return [];
  }
}
