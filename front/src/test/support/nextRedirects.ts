/**
 * The Location Next answers for a URL, resolved through Next's OWN redirect
 * matcher and destination builder (the functions `server/lib/router-utils`
 * runs: `getPathMatch` with the options filesystem.ts gives a custom route,
 * `prepareDestination` as resolve-routes calls it for a redirect) — so a test
 * proves an empty `:path*`, the query carried across, and first-match order.
 */
import { getPathMatch } from "next/dist/shared/lib/router/utils/path-match";
import { prepareDestination } from "next/dist/shared/lib/router/utils/prepare-destination";

import type { redirects } from "@/edition/redirects";

export type RedirectRule = Awaited<ReturnType<typeof redirects>>[number];

/** The Location Next answers for a URL, or null when no redirect matches. */
export function resolveRedirect(all: RedirectRule[], url: string): { location: string; permanent: boolean } | null {
  const parsed = new URL(url, "https://postory.io");
  const query: Record<string, string | string[]> = {};
  for (const key of new Set(parsed.searchParams.keys())) {
    const values = parsed.searchParams.getAll(key);
    query[key] = values.length > 1 ? values : values[0];
  }
  for (const rule of all) {
    if (rule.has || rule.missing) throw new Error(`unexpected has/missing on ${rule.source}`);
    const params = getPathMatch(rule.source, { strict: true, removeUnnamedParams: true })(parsed.pathname);
    if (params === false) continue;
    const { parsedDestination } = prepareDestination({
      appendParamsToQuery: false,
      destination: rule.destination,
      params,
      query,
    });
    const search = new URLSearchParams();
    for (const [key, value] of Object.entries(parsedDestination.query)) {
      for (const v of Array.isArray(value) ? value : [value]) search.append(key, String(v));
    }
    const origin = parsedDestination.hostname
      ? `${parsedDestination.protocol}//${parsedDestination.hostname}${parsedDestination.port ? `:${parsedDestination.port}` : ""}`
      : "";
    const qs = search.toString();
    return {
      location: `${origin}${parsedDestination.pathname.replace(/\/{2,}/g, "/")}${qs ? `?${qs}` : ""}${parsedDestination.hash ?? ""}`,
      permanent: !!rule.permanent,
    };
  }
  return null;
}
