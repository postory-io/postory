import { NextResponse } from "next/server";

import { getAnalyticsClient } from "@/lib/analytics-server";

/**
 * Collector for Content-Security-Policy violation reports.
 *
 * The report-only policy (`security-headers.ts`, sent by `next.config.ts`) had
 * no `report-uri`, so it blocked nothing *and* recorded nothing — there was
 * never any data on which to decide whether the full policy could be enforced.
 * This is that data.
 *
 * Reports land in product analytics as `csp_violation`. The directive breakdown is what
 * says whether enforcing is safe: `img-src` hits are avatar CDNs we have to
 * allowlist first, while `form-action` or `connect-src` hits on a chat page are
 * worth looking at closely.
 */

/** Browsers send one of two shapes depending on age and directive. */
interface LegacyReport {
  "csp-report"?: Record<string, unknown>;
}

interface ReportingApiEntry {
  type?: string;
  body?: Record<string, unknown>;
}

function normalise(payload: unknown): Array<Record<string, unknown>> {
  if (Array.isArray(payload)) {
    // Reporting API: an array of envelopes, possibly mixed with other types.
    return (payload as ReportingApiEntry[])
      .filter((entry) => !entry?.type || entry.type === "csp-violation")
      .map((entry) => entry?.body ?? {})
      .filter((body) => Object.keys(body).length > 0);
  }
  const legacy = (payload as LegacyReport)?.["csp-report"];
  if (legacy && typeof legacy === "object") return [legacy];
  return [];
}

/** A page address is far shorter; the sender of a report is anyone. */
const MAX_VALUE = 2048;

function pick(body: Record<string, unknown>, ...keys: string[]): string | undefined {
  for (const key of keys) {
    const value = body[key];
    if (typeof value === "string" && value) return value.slice(0, MAX_VALUE);
  }
  return undefined;
}

export async function POST(request: Request) {
  // Always 204, whatever happens. A collector that errors makes the browser
  // retry and turns a reporting problem into a traffic problem, and there is no
  // caller to inform — the browser discards the response body regardless.
  try {
    const payload = await request.json();

    for (const body of normalise(payload).slice(0, 10)) {
      const directive = pick(body, "effectiveDirective", "effective-directive", "violated-directive");

      // Extension and injected-script noise dominates real CSP reports; the
      // blocked URI scheme is the reliable tell, same as the $exception filter
      // in AnalyticsProvider.
      const blocked = pick(body, "blockedURL", "blocked-uri") ?? "";
      if (/^(moz|chrome|safari|safari-web|ms-browser)-extension:/.test(blocked)) continue;

      getAnalyticsClient().capture({
        distinctId: "csp-reporter",
        event: "csp_violation",
        properties: {
          directive,
          blocked_uri: blocked,
          document_uri: pick(body, "documentURL", "document-uri"),
          source_file: pick(body, "sourceFile", "source-file"),
          disposition: pick(body, "disposition") ?? "report",
        },
      });
    }
  } catch {
    // Malformed report — nothing to do and nothing to say.
  }

  return new NextResponse(null, { status: 204 });
}
