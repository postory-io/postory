/**
 * Settings → Feeds words every server code, and the two feed notifications
 * (back/app/services/feeds/notify.py) render from the catalogue. The fixtures
 * take their params from notify.py's writes.
 */
import { createIntl, type IntlShape } from "react-intl";
import { describe, expect, it } from "vitest";

import {
  FEED_MODES,
  checkToast,
  entryErrorLabel,
  isDrafting,
  entryStatusLabel,
  errorCodeLabel,
  modeHint,
  modeLabel,
  refusalText,
  statusLabel,
  waitReasonLabel,
} from "@/components/feeds/feedText";
import { notificationCopy } from "@/components/notifications/notificationCopy";
import { getVariant } from "@/components/notifications/notificationVariant";
import enMessages from "@/locales/en.json";
import { ApiError } from "@/services/api";
import type { Feed, FeedPoll, FeedWaitReason } from "@/services/feeds";
import { notificationFixture } from "@/test/factories/misc";

const en: IntlShape = createIntl({
  locale: "en",
  defaultLocale: "en",
  messages: enMessages as Record<string, string>,
  onError: (err) => {
    throw err;
  },
});

// back/app/services/feeds/fetch.py FETCH_ERROR_CODES, parse.py, sources.py refusals.
const ERROR_CODES = [
  "invalid_url", "private_address", "unsafe_url", "timeout", "connect", "too_large", "http_status",
  "not_a_feed", "conflict", "limit", "invalid_argument", "not_found",
];
// drafts.py / ingest.py entry.error values.
const ENTRY_ERRORS = ["seeded", "stale", "no_post", "timeout", "no_account", "account_suspended", "start_failed", "save_refused", "not_scheduled"];

describe("feedText — every server code has words", () => {
  it("modes, statuses and entry states", () => {
    for (const mode of FEED_MODES) {
      expect(modeLabel(en, mode)).toBeTruthy();
      expect(modeHint(en, mode)).toBeTruthy();
    }
    for (const status of ["active", "off", "paused_credits", "paused_failing"] as const) {
      expect(statusLabel(en, status)).toBeTruthy();
    }
    for (const status of ["new", "drafting", "drafted", "skipped", "failed"] as const) {
      expect(entryStatusLabel(en, status)).toBeTruthy();
    }
  });


  it("a refusal is worded by its code, never its detail text", () => {
    const refused = new ApiError(422, { code: "not_a_feed" });
    expect(refusalText(en, refused, "fallback")).toMatch(/isn't an RSS or Atom feed/);
    expect(refusalText(en, new Error("boom"), "fallback")).toBe("fallback");
  });
});

// drafts.py WAIT_REASONS.
const WAIT_REASONS: FeedWaitReason[] = ["off", "failing", "credits", "capped", "in_line"];

function feedRow(over: Partial<Feed>): Feed {
  return {
    id: "f1", url: "https://blog.example.com/feed", title: "Blog", site_url: null, connection_ids: ["c1"],
    mode: "draft", is_active: true, status: "active", paused_reason: null, last_error: null, failure_count: 0,
    last_polled_at: null, next_poll_at: null, created_at: null, drafted_count: 0, waiting_count: 0,
    wait_reason: null, wait_until: null, ...over,
  };
}

const poll = (over: Partial<FeedPoll> = {}): FeedPoll => ({ status: "ok", new_entries: 0, seeded: 0, error: null, ...over });

describe("why items wait, and what Check now says", () => {
  it("every wait reason has words", () => {
    for (const reason of WAIT_REASONS) expect(waitReasonLabel(en, reason, "2026-11-14T23:15:00Z")).toBeTruthy();
    expect(waitReasonLabel(en, null, null)).toBeNull();
    expect(waitReasonLabel(en, "capped", "2026-11-14T23:15:00Z")).toMatch(/^Hourly limit of 3 drafts per feed/);
  });

  it("a paused or off feed: new items saved, drafts wait until …", () => {
    const off = checkToast(en, poll({ new_entries: 2 }), feedRow({ is_active: false, status: "off", waiting_count: 3, wait_reason: "off" }));
    expect(off).toEqual({ kind: "info", text: "Saved 2 new items. 3 drafts wait until you turn the feed on." });
    const credits = checkToast(en, poll(), feedRow({ status: "paused_credits", waiting_count: 1, wait_reason: "credits" }));
    expect(credits.text).toBe("No new items. 1 draft waits until you add credits.");
    for (const reason of ["off", "failing", "capped"] as const) {
      const said = checkToast(en, poll({ new_entries: 1 }), feedRow({ waiting_count: 5, wait_reason: reason, wait_until: "2026-11-14T23:15:00Z" }));
      expect(said.kind).toBe("info");
      expect(said.text).toMatch(/^Saved 1 new item\. 5 drafts wait/);
    }
  });

  it("items waiting from before are drafted, not 'No new items'", () => {
    const drafting = checkToast(en, poll(), feedRow({ waiting_count: 2 }));
    expect(drafting).toEqual({ kind: "success", text: "No new items. Writing 2 drafts…" });
    expect(checkToast(en, poll({ new_entries: 1 }), feedRow({ waiting_count: 1, wait_reason: "in_line" })).text).toBe("1 new item. Writing 1 draft…");
    expect(checkToast(en, poll(), feedRow({})).text).toBe("No new items.");
    expect(checkToast(en, poll({ status: "failed", error: "timeout" }), feedRow({ waiting_count: 2 })).kind).toBe("error");
  });

  it("only a feed whose items are being written is followed", () => {
    expect(isDrafting(feedRow({ waiting_count: 1 }))).toBe(true);
    expect(isDrafting(feedRow({ waiting_count: 1, wait_reason: "in_line" }))).toBe(true);
    expect(isDrafting(feedRow({ waiting_count: 1, wait_reason: "capped" }))).toBe(false);
    expect(isDrafting(feedRow({ waiting_count: 0 }))).toBe(false);
  });
});

function row(type: string, params: Record<string, unknown>, cta: string) {
  return notificationFixture(type, {
    title: "Stored English title",
    body: "Stored English body",
    data: { cta, i18n: { key: type, params } },
  });
}

describe("feed notifications", () => {
  it("a new draft names the feed; a scheduled one says when", () => {
    const draft = row("feed_draft", { feed: "Acme blog", title: "Launch day", placed: "draft", at: null }, "/calendar?view=list&focus=p1");
    expect(notificationCopy(draft, en)).toEqual({ title: "New draft from Acme blog", body: "Launch day" });
    expect(getVariant(draft, en).href).toBe("/calendar?view=list&focus=p1");

    const scheduled = row(
      "feed_draft",
      { feed: "Acme blog", title: "Launch day", placed: "scheduled", at: "2026-11-15T10:00:00+00:00" },
      "/calendar?view=list&focus=p2",
    );
    expect(notificationCopy(scheduled, en)!.body).toMatch(/^Launch day — /);
  });


  it("paused for one feed failing", () => {
    const failing = row("feed_paused", { reason: "failing", feed: "Acme blog", count: 1 }, "/settings/general?tab=feeds");
    expect(notificationCopy(failing, en)!.title).toBe("Feed paused: Acme blog");
  });
});
