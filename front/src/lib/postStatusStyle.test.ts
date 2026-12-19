/**
 * `lib/postStatusStyle.ts` is the single source of truth for how a scheduled post
 * presents itself — PostStatusBadge, ScheduleIndicator and every calendar cell read
 * from it. Two things break silently here:
 *
 *  1. The `pending` refinements. `overdue` must beat `mode === "reminder"`, and both
 *     must apply ONLY to `pending` — a published reminder that renders as "overdue"
 *     tells the user their post failed when it did not.
 *  2. `labelKey`. It is fed straight into `intl.formatMessage`, so a key renamed in
 *     `en.json` degrades to the lowercase English `defaultLabel` forever, with no
 *     type error and no runtime warning in the default locale.
 */
import { describe, expect, test } from "vitest";

import enMessages from "@/locales/en.json";
import type { ScheduledPostStatus } from "@/types/scheduled-post";

import {
  postStatusBorderClass,
  postStatusTintClass,
  resolvePostStatus,
  type PostStatusStyle,
} from "./postStatusStyle";

const ALL_STATUSES: ScheduledPostStatus[] = [
  "pending",
  "publishing",
  "published",
  "failed",
  "cancelled",
  "skipped",
  "reminded",
];

const catalogue = enMessages as Record<string, string>;

describe("resolvePostStatus", () => {
  // The wire status is NOT the display status. `pending` reads "scheduled",
  // `failed` reads "error"; renaming one of these changes copy across the app.
  test.each<[ScheduledPostStatus, string]>([
    ["pending", "scheduled"],
    ["publishing", "posting"],
    ["published", "posted"],
    ["failed", "error"],
    ["cancelled", "cancelled"],
    ["skipped", "skipped"],
    ["reminded", "reminded"],
  ])("%s maps to the %s display style", (status, key) => {
    expect(resolvePostStatus(status).key).toBe(key);
  });

  test("a pending post past its time reads as overdue", () => {
    expect(resolvePostStatus("pending", true).key).toBe("overdue");
  });

  // A manual-publish post must never look like it will auto-publish.
  test("a pending reminder that is not yet due reads as reminder", () => {
    expect(resolvePostStatus("pending", false, "reminder").key).toBe("reminder");
  });

  // P0. Overdue wins: "you need to act" outranks "this is a reminder".
  test("overdue beats reminder when both apply", () => {
    expect(resolvePostStatus("pending", true, "reminder").key).toBe("overdue");
  });

  // The refinements are scoped to `pending`. A published post carrying a
  // stale `overdue` flag must still read as posted.
  test.each<ScheduledPostStatus>(["published", "failed", "cancelled", "skipped", "publishing"])(
    "%s ignores the overdue and reminder refinements",
    (status) => {
      expect(resolvePostStatus(status, true, "reminder")).toBe(resolvePostStatus(status));
    },
  );

  // `reminded` is its own DB status; the nudge already fired, so it must not
  // be re-flagged as overdue.
  test("reminded stays reminded even when overdue", () => {
    expect(resolvePostStatus("reminded", true).key).toBe("reminded");
  });

  // The backend can add a status before the FE knows about it. Falling back
  // to SCHEDULED keeps the card rendering instead of crashing the list.
  test("an unknown status falls back to scheduled without throwing", () => {
    expect(resolvePostStatus("bogus" as ScheduledPostStatus).key).toBe("scheduled");
  });
});

describe("every status style", () => {
  const styles: PostStatusStyle[] = [
    ...ALL_STATUSES.map((s) => resolvePostStatus(s)),
    resolvePostStatus("pending", true),
    resolvePostStatus("pending", false, "reminder"),
  ];

  // Only the in-progress state animates. A spinning "posted" check reads as
  // "still working" and users wait for something that already finished.
  test("only posting spins", () => {
    for (const style of styles) {
      expect(style.spin === true).toBe(style.key === "posting");
    }
  });

  // A missing class slot renders an unstyled pill, which looks like a bug
  // rather than a status.
  test("all six class slots are non-empty", () => {
    for (const style of styles) {
      for (const slot of [
        "iconClass",
        "badgeClass",
        "ringClass",
        "tintClass",
        "textClass",
        "borderClass",
      ] as const) {
        expect(style[slot], `${style.key}.${slot}`).toBeTruthy();
      }
    }
  });

  // P0. `labelKey` goes straight into `intl.formatMessage`. A key missing
  // from `en.json` silently renders the lowercase `defaultLabel` forever.
  test("every labelKey exists in the en catalogue", () => {
    const missing = styles
      .map((s) => s.labelKey)
      .filter((key) => typeof catalogue[key] !== "string");
    expect(missing).toEqual([]);
  });

  test("every style carries an English fallback and a distinct key", () => {
    for (const style of styles) {
      expect(style.defaultLabel).toBeTruthy();
      // A lucide icon is a forwardRef object, not a plain function component.
      expect(style.Icon).toBeTruthy();
    }
    expect(new Set(styles.map((s) => s.key)).size).toBe(styles.length);
  });
});

describe("class-slot convenience wrappers", () => {
  // The wrappers must not drift from `resolvePostStatus`; they take the same
  // refinement arguments and callers assume they agree.
  test.each<[ScheduledPostStatus, boolean | undefined, "auto" | "reminder" | undefined]>([
    ["pending", undefined, undefined],
    ["pending", true, undefined],
    ["pending", false, "reminder"],
    ["pending", true, "reminder"],
    ["published", true, "reminder"],
  ])("border/tint for (%s, %s, %s) match resolvePostStatus", (status, overdue, mode) => {
    const style = resolvePostStatus(status, overdue, mode);
    expect(postStatusBorderClass(status, overdue, mode)).toBe(style.borderClass);
    expect(postStatusTintClass(status, overdue, mode)).toBe(style.tintClass);
  });
});

describe("a delivery refused for a deleted gallery file", () => {
  test("keeps the failed look and reads Needs new media; only a failed row does", () => {
    const style = resolvePostStatus("failed", undefined, undefined, "media_unavailable");
    expect(style.labelKey).toBe("calendar.card.status_needs_media");
    expect((enMessages as Record<string, string>)[style.labelKey]).toBe("Needs new media");
    expect(style.dotClass).toBe(resolvePostStatus("failed").dotClass);
    expect(resolvePostStatus("failed", undefined, undefined, "auth").labelKey).toBe("post_status.error");
    expect(resolvePostStatus("published", undefined, undefined, "media_unavailable").labelKey).toBe("post_status.posted");
  });
});
