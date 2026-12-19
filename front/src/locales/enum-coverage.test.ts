/**
 * N4 — catalogue <-> SERVER-ENUM coverage, for the English catalogue.
 *
 * A wire enum whose display string is looked up by key (`intl.formatMessage(id)`)
 * silently degrades when the key is absent: react-intl swallows MISSING_TRANSLATION
 * and renders the call site's English `defaultMessage`, with zero warning. The
 * scheduled-post STATUS is the server enum rendered through the catalogue, so a
 * missing `post_status.*` key is a real regression. (That es and de carry the same
 * keys is `node scripts/i18n.mjs check`'s.)
 */
import { describe, expect, it } from "vitest";

import enMessages from "@/locales/en.json";
import { resolvePostStatus } from "@/lib/postStatusStyle";
import type { ScheduledPostStatus } from "@/types/scheduled-post";

type Catalogue = Record<string, string>;
const en = enMessages as Catalogue;

const has = (cat: Catalogue, key: string): boolean => typeof cat[key] === "string";

// ---------------------------------------------------------------------------
// STATUS — the ONE server enum rendered through the catalogue.
//
// `lib/postStatusStyle.ts` maps every wire `ScheduledPostStatus` (+ the two
// pending refinements: `overdue`, `mode === "reminder"`) to a `labelKey` that
// is fed straight into `intl.formatMessage`. Plus the composer-only `draft`
// status that has no ScheduledPost row. That is the full
// set of `post_status.*` ids the app can ask the catalogue to translate.
// ---------------------------------------------------------------------------
describe("server enum: scheduled-post status (catalogue-backed)", () => {
  const WIRE_STATUSES: ScheduledPostStatus[] = [
    "pending",
    "publishing",
    "published",
    "failed",
    "cancelled",
    "skipped",
    "reminded",
  ];

  // Every labelKey resolvePostStatus can actually produce, dynamically — the
  // same construction PostStatusBadge / ScheduleIndicator use at render time.
  const dynamicLabelKeys = [
    ...WIRE_STATUSES.map((s) => resolvePostStatus(s).labelKey),
    resolvePostStatus("pending", true).labelKey, // -> post_status.overdue
    resolvePostStatus("pending", false, "reminder").labelKey, // -> post_status.reminder
  ];

  // The status the composer shows for a post that has no wire row yet.
  const COMPOSER_ONLY = ["post_status.draft"];

  const ALL_STATUS_KEYS = [...new Set([...dynamicLabelKeys, ...COMPOSER_ONLY])];

  it("resolvePostStatus produces the 9 distinct labelKeys we expect", () => {
    // Guards the enumeration itself: if a status/refinement is added or a key is
    // renamed in source, the count moves and this test forces a look here first.
    expect(new Set(dynamicLabelKeys).size).toBe(9);
    expect(ALL_STATUS_KEYS).toHaveLength(10);
  });

  it("en.json defines every status labelKey — no English fallback-to-id gap", () => {
    const missing = ALL_STATUS_KEYS.filter((k) => !has(en, k));
    expect(missing).toEqual([]);
  });
});
