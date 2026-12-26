/**
 * A row's title/body in the viewer's locale, from the structured copy the back
 * stores in `data.i18n` (back/app/services/notifications.py → `i18n`).
 *
 * Fixtures take their params from the producers' writes (the back tests pin
 * those): a key or param renamed on one side only falls back to stored English
 * here, silently — so each producer key has a case below.
 */
import { createIntl, type IntlShape } from "react-intl";
import { describe, expect, it } from "vitest";

import enMessages from "@/locales/en.json";
import { notificationFixture } from "@/test/factories/misc";
import type { Notification } from "@/types/notification";

import { notificationCopy } from "./notificationCopy";
import { getVariant } from "./notificationVariant";

const en: IntlShape = createIntl({
  locale: "en",
  defaultLocale: "en",
  messages: enMessages as Record<string, string>,
  // A missing catalogue key or a bad ICU argument fails the test.
  onError: (err) => {
    throw err;
  },
});

function row(type: string, key: string, params: Record<string, unknown>, extra: Partial<Notification> = {}) {
  return notificationFixture(type, {
    title: "Stored English title",
    body: "Stored English body",
    data: { i18n: { key, params } },
    ...extra,
  });
}

/** Every key a producer writes, with params shaped like its write. */
const PRODUCER_ROWS: Array<[string, string, Record<string, unknown>]> = [
  ["post_failed", "post_failed", { platform: "X", handle: "acme", failure_code: "rate_limited", published_part_count: 1, part_count: 3, fix: "republish" }],
  ["post_failed", "post_failed", { platform: "Threads", handle: "acme", failure_code: "client_error", media_reason: "threads_video_too_long", published_part_count: 0, part_count: 1, fix: "republish" }],
  ["post_failed", "post_failed_dead_connection", { platform: "Threads", handle: null, count: 3 }],
  ["mcp_publish", "mcp_publish", { handle: "acme", client_name: "Claude", client_kind: "ai_app", client_label: "Claude" }],
  ["mcp_publish", "mcp_publish", { handle: "acme", client_name: "API key · n8n", client_kind: "api_key", client_label: "n8n" }],
  ["mcp_schedule_skipped", "mcp_schedule_skipped", { handle: "acme", paused: true }],
  ["mcp_schedule_skipped", "mcp_schedule_skipped", { handle: "acme", paused: false, client_kind: "api_key", client_label: "n8n" }],
  ["mcp_schedule_skipped", "mcp_schedule_skipped", { handle: null, paused: true, client_kind: "api_key", client_label: "laptop" }],
  ["mcp_schedule_skipped", "mcp_reply_paced", { handle: null }],
  ["mcp_approval_pending", "mcp_approval_pending", { client_name: null, kind: "bulk", count: 5, handle: "acme", scheduled_at: null }],
  ["mcp_approval_pending", "mcp_approval_pending", { client_name: "API key · n8n", client_kind: "api_key", client_label: "n8n", kind: "publish", count: 1, handle: "acme" }],
  ["webhook_turned_off", "webhook_turned_off", { name: "n8n flow", days: 3 }],
  ["auto_run_issue", "connection_auth", { platform: "Bluesky", handle: "acme.bsky.social" }],
  ["auto_run_issue", "connection_removed", { platform: "YouTube" }],
  ["repeat_paused", "repeat_paused", {}],
  ["scheduled_reminder", "scheduled_reminder", { scheduled_at: "2026-05-16T09:00:00+00:00", tz: "Europe/Kyiv" }],
  ["auto_run_issue", "auto_run_failure", { tool: "xdata", handle: null, platform: "X", reason: "The run could not be completed.", ending: "retry" }],
];

describe("notificationCopy — every producer key renders from the catalogue", () => {
  it.each(PRODUCER_ROWS)("%s / %s", (type, key, params) => {
    const copy = notificationCopy(row(type, key, params), en);
    expect(copy).not.toBeNull();
    expect(copy!.title).not.toBe("Stored English title");
    expect(copy!.title).not.toMatch(/notifications\.copy/);
  });
});

describe("notificationCopy — a webhook that turned itself off", () => {
  it("names the webhook and the days", () => {
    const n = row("webhook_turned_off", "webhook_turned_off", { name: "n8n flow", days: 3 });
    expect(notificationCopy(n, en)).toEqual({
      title: "Webhook turned off: n8n flow",
      body: "Postory could not deliver to this webhook for 3 days, so it turned it off. Fix your endpoint, then turn the webhook back on.",
    });
  });
});

describe("notificationCopy — a lost connection names the account as its network does", () => {
  it("writes the network's own prefix, and @ for a row written before it was sent", () => {
    const page = row("auto_run_issue", "connection_auth", { platform: "Facebook", handle: "Reverie.studio", handle_prefix: "" });
    expect(notificationCopy(page, en)?.body).toMatch(/^Postory can no longer access Reverie\.studio\. /);
    const legacy = row("auto_run_issue", "connection_auth", { platform: "X", handle: "acme" });
    expect(notificationCopy(legacy, en)?.body).toMatch(/^Postory can no longer access @acme\. /);
  });
});

describe("notificationCopy — a comment added to a live post that did not go out", () => {
  it("names the comment and says the post is live, never that the post failed", () => {
    const say = (params: Record<string, unknown>) => notificationCopy(row("post_failed", "post_failed", {
      platform: "X", handle: "acme", comment: true, published_part_count: 1, part_count: 2, fix: "republish", ...params,
    }), en);
    expect(say({ failure_code: "client_error" })).toEqual({
      title: "Your comment under a post on @acme (X) wasn't sent",
      body: "X rejected this comment. Check its text. The post itself is live. You can add the comment again from its menu.",
    });
    expect(say({ failure_code: "auth", fix: "reconnect" })?.body).toMatch(/Reconnect the channel, then add the comment again\.$/);
    expect(say({ failure_code: "some_new_code" })?.body).toMatch(/^The comment didn't go out\. /);
  });
});

describe("notificationCopy — a title names a Page bare, as its network does", () => {
  it("drops the @ where the row carries the network's empty prefix, keeps it for a legacy row", () => {
    const page = { platform: "Facebook", handle: "qa.page", handle_prefix: "" };
    expect(notificationCopy(row("post_failed", "post_failed", { ...page, failure_code: "client_error" }), en)?.title)
      .toBe("Your post to qa.page (Facebook) didn't publish");
    expect(notificationCopy(row("post_failed", "post_failed_dead_connection", { ...page, count: 2 }), en)?.title)
      .toBe("qa.page needs reconnecting");
    expect(notificationCopy(row("post_failed", "auto_plug_failed", { ...page, error_code: "platform_error" }), en)?.title)
      .toBe("Auto-plug failed on qa.page (Facebook)");
    const legacy = row("post_failed", "post_failed", { platform: "X", handle: "acme", failure_code: "client_error" });
    expect(notificationCopy(legacy, en)?.title).toBe("Your post to @acme (X) didn't publish");
    expect(notificationCopy(row("mcp_publish", "mcp_publish", { handle: "acme" }), en)?.title)
      .toBe("An AI agent published to @acme");
  });
});

describe("notificationCopy — a failed reply is named a reply", () => {
  it("names whom it answered, with the network's prefix", () => {
    const ig = { platform: "Instagram", handle: "qa.insta", handle_prefix: "@", failure_code: "client_error", reply: true };
    expect(notificationCopy(row("post_failed", "post_failed", { ...ig, reply_to: "olena" }), en)?.title)
      .toBe("Your reply to @olena on Instagram didn't send");
    const fb = { platform: "Facebook", handle: "qa.page", handle_prefix: "", failure_code: "client_error", reply: true };
    expect(notificationCopy(row("post_failed", "post_failed", { ...fb, reply_to: "Olena K" }), en)?.title)
      .toBe("Your reply to Olena K on Facebook didn't send");
    expect(notificationCopy(row("post_failed", "post_failed", { ...fb, reply_to: null }), en)?.title)
      .toBe("Your reply on Facebook didn't send");
  });

  it("says the reply wasn't sent and how to send it again, never 'this post … republish'", () => {
    const ig = { platform: "Instagram", handle: "qa.insta", handle_prefix: "@", reply: true, reply_to: "olena", fix: "republish" };
    expect(notificationCopy(row("post_failed", "post_failed", { ...ig, failure_code: "client_error" }), en)?.body)
      .toBe("Instagram rejected this reply. Check its text. The reply is still saved — open it, fix it and send it again.");
    expect(notificationCopy(row("post_failed", "post_failed", { ...ig, failure_code: "something_new" }), en)?.body)
      .toBe("The reply wasn't sent. The reply is still saved — open it, fix it and send it again.");
    // A post keeps the post's words.
    const post = { ...ig, reply: undefined, reply_to: undefined, failure_code: "client_error" };
    expect(notificationCopy(row("post_failed", "post_failed", post), en)?.body)
      .toBe("Instagram rejected this post. Check its text and media. The post is still saved — fix it and republish.");
  });

  it("names no network for a paced-out reply without a handle (an Instagram or Facebook row too)", () => {
    expect(notificationCopy(row("mcp_schedule_skipped", "mcp_reply_paced", { handle: null }), en)?.title)
      .toBe("A reply to your channel was not sent");
  });
});

describe("notificationCopy — a key-made publish is no AI app", () => {
  it("names the key", () => {
    const n = row("mcp_publish", "mcp_publish", {
      handle: "acme", client_name: "API key · n8n", client_kind: "api_key", client_label: "n8n",
    });
    expect(notificationCopy(n, en)).toEqual({
      title: "Published to @acme with an API key",
      body: "API key · n8n published this post through Postory.",
    });
  });
});

describe("notificationCopy — a key's skipped schedule and waiting approval", () => {
  it("words the skipped post by who queued it", () => {
    const key = row("mcp_schedule_skipped", "mcp_schedule_skipped", {
      handle: "acme", paused: false, client_kind: "api_key", client_label: "n8n",
    });
    expect(notificationCopy(key, en)).toEqual({
      title: "Not published: scheduled API-key post to @acme",
      body: "The API key that queued it no longer has permission to publish. Open the post to publish or reschedule it yourself.",
    });
    const paused = row("mcp_schedule_skipped", "mcp_schedule_skipped", {
      handle: null, paused: true, client_kind: "api_key", client_label: "laptop",
    });
    expect(notificationCopy(paused, en)).toEqual({
      title: "Not published: scheduled API-key post to your channel",
      body: "API access was paused when it was due. Open the post to publish or reschedule it yourself.",
    });
    // An AI app's row and an older row with no kind keep the AI-app words.
    const app = row("mcp_schedule_skipped", "mcp_schedule_skipped", { handle: "acme", paused: true, client_kind: "ai_app", client_label: "Claude" });
    expect(notificationCopy(app, en)!.title).toBe("Not published: scheduled AI-app post to @acme");
  });

  it("names the waiting key in the approval title", () => {
    const n = row("mcp_approval_pending", "mcp_approval_pending", {
      client_name: "API key · n8n", client_kind: "api_key", client_label: "n8n", kind: "publish", count: 1, handle: "acme",
    });
    expect(notificationCopy(n, en)!.title).toBe("API key · n8n is waiting for your approval");
  });
});

describe("notificationCopy — the brief's acceptance rows", () => {



  it("publish failure: the reason from its code, the platform and handle as params", () => {
    const n = row("post_failed", "post_failed", {
      platform: "X", handle: "acme", failure_code: "client_error", published_part_count: 0, part_count: 1, fix: "republish",
    });
    expect(notificationCopy(n, en)).toEqual({
      title: "Your post to @acme (X) didn't publish",
      body: "X rejected this post. Check its text and media. The post is still saved — fix it and republish.",
    });
  });

  it("publish failure: Threads' media reason says why", () => {
    const n = row("post_failed", "post_failed", {
      platform: "Threads", handle: "acme", failure_code: "client_error", media_reason: "threads_video_too_long",
      published_part_count: 0, part_count: 1, fix: "republish",
    });
    expect(notificationCopy(n, en)!.body).toBe(
      "Threads rejected the video: it is longer than Threads allows (5 minutes max). The post is still saved — fix it and republish.",
    );
    // An unknown reason keeps the generic client-error line.
    const unknown = row("post_failed", "post_failed", {
      platform: "Threads", handle: null, failure_code: "client_error", media_reason: "something_new",
      published_part_count: 0, part_count: 1, fix: "republish",
    });
    expect(notificationCopy(unknown, en)!.body).toMatch(/^Threads rejected this post\. Check its text and media\./);
  });


  it("publish failure on removed media blames no platform", () => {
    const n = row("post_failed", "post_failed", {
      platform: "X", handle: "acme", failure_code: "media_unavailable", published_part_count: 0, part_count: 1, fix: "republish",
    });
    expect(notificationCopy(n, en)!.body).toMatch(
      /^An image or video on this post was removed before it went out\. Re-attach it and publish again\./,
    );
    expect(notificationCopy(n, en)!.body).not.toMatch(/rejected/);
  });


});

describe("notificationCopy — falls back to the stored text", () => {
  it("a legacy row with no i18n", () => {
    const legacy = notificationFixture("usage_limit_warning", {
      title: "Credit balance update",
      body: "You have 1850.0 credits remaining.",
      data: { remaining: 1850.0 },
    });
    expect(notificationCopy(legacy, en)).toBeNull();
    const v = getVariant(legacy, en);
    expect(v.title).toBe("Credit balance update");
    expect(v.body).toBe("You have 1850.0 credits remaining.");
  });

  it("an unknown key, or params a key cannot be worded from", () => {
    expect(notificationCopy(row("x", "some_future_key", {}), en)).toBeNull();
    expect(notificationCopy(row("usage_limit_warning", "usage_limit_warning", { remaining: "lots" }), en)).toBeNull();
    expect(notificationCopy(row("post_failed", "post_failed", { platform: null }), en)).toBeNull();
  });

});

describe("notificationCopy — dates and zones", () => {
  it("a reminder's time is shown in the zone the producer stored", () => {
    const n = row("scheduled_reminder", "scheduled_reminder", { scheduled_at: "2026-05-16T09:00:00+00:00", tz: "Europe/Kyiv" });
    expect(notificationCopy(n, en)!.body).toMatch(/^Scheduled for May 16, 12:00\sPM — publish it now$/);
  });
});

describe("notificationCopy — the plan's own rows", () => {

  it("leaves a row made before the ISO date to its stored English", () => {
    const old = row("plan_gift_started", "plan_gift_started", { plan: "Starter", on: "January 13", credits: 1000 });
    expect(notificationCopy(old, en)).toBeNull();
    expect(notificationCopy(row("plan_ended", "plan_ended", { what: "free trial", free_month: false, paused: 0 }), en)).toBeNull();
  });
});
