/**
 * OAuth landing pages capture through `captureWhenReady`, never a raw
 * `analytics.capture(`.
 *
 * Every `…/callback/page.tsx` and `/browser-handoff` is reached by a full page
 * load from the provider, and its failure branches capture on mount — before
 * the deferred `analytics.init()` (AnalyticsProvider), which DROPS a raw capture.
 * A raw capture there loses the `redirect_*` and X-connect failure events,
 * so the connect funnel undercounts its failures.
 */
import { readFileSync, readdirSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const APP = path.join(__dirname, "[lang]");

function landingPages(): string[] {
  const callbacks = (readdirSync(APP, { recursive: true }) as string[])
    .map((rel) => rel.split(path.sep).join("/"))
    .filter((rel) => rel.endsWith("/callback/page.tsx"));
  return [...callbacks, "browser-handoff/page.tsx"].sort();
}

describe("OAuth landing pages", () => {
  it("finds the callback pages it guards", () => {
    const pages = landingPages();
    expect(pages).toContain("accounts/x/callback/page.tsx");
    expect(pages).toContain("auth/google/callback/page.tsx");
    expect(pages.length).toBeGreaterThanOrEqual(8);
  });

  it("capture only through captureWhenReady", () => {
    const offenders = landingPages().filter((rel) =>
      /\b(?:analytics|productAnalytics)\.capture\(/.test(readFileSync(path.join(APP, rel), "utf8")),
    );
    expect(
      offenders,
      "These pages land on a full page load, before the analytics library is loaded, " +
        "where a raw analytics.capture( is dropped. Use captureWhenReady (and " +
        "identifyWhenReady) from lib/analyticsReady.ts instead.",
    ).toEqual([]);
  });
});
