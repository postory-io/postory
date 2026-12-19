import { safeLocalStorage } from "@/lib/safeStorage";

const KEY = "postory_pending_auth_next";
const TTL_MS = 60 * 60 * 1000;

export function setPendingAuthNext(path: string | null): void {
  if (!path) return;
  safeLocalStorage.setItem(KEY, JSON.stringify({ path, ts: Date.now() }));
}

export function consumePendingAuthNext(): string | null {
  const raw = safeLocalStorage.getItem(KEY);
  if (!raw) return null;
  safeLocalStorage.removeItem(KEY);
  try {
    const parsed = JSON.parse(raw) as { path?: unknown; ts?: unknown };
    if (
      typeof parsed.path !== "string" ||
      typeof parsed.ts !== "number" ||
      Date.now() - parsed.ts > TTL_MS
    ) {
      return null;
    }
    return parsed.path;
  } catch {
    return null;
  }
}
