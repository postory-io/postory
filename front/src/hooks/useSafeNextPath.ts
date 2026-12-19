"use client";

import { useSearchParams } from "next/navigation";

export function safeNextPath(next: string | null | undefined): string | null {
  if (!next) return null;
  // Browsers strip TAB/LF/CR during URL parsing, so `/\n/evil.com` becomes the
  // external protocol-relative URL `//evil.com` unless controls are rejected
  // before navigation.
  if (/[\u0000-\u001F\u007F]/.test(next)) return null;
  if (!next.startsWith("/") || next.startsWith("//") || next.includes("\\")) {
    return null;
  }
  const path = next.split(/[?#]/, 1)[0];
  if (path.includes(":")) return null;
  return next;
}

/**
 * Post-auth destination override (`?next=/some/internal/path`), used by feature
 * funnels (e.g. Profile Audit's marketing CTA) so signing up lands the user on
 * the feature instead of the generic dashboard.
 *
 * Only same-origin absolute paths are honored — anything else (external URLs,
 * protocol-relative `//host`, backslash tricks) is discarded so a crafted link
 * can't turn the auth pages into an open redirect.
 */
export function useSafeNextPath(): string | null {
  const searchParams = useSearchParams();
  return safeNextPath(searchParams.get("next"));
}
