import { createIntl } from "react-intl";
import { describe, expect, it } from "vitest";

import enMessages from "@/locales/en.json";
import { homeAccount, homeAttention } from "@/test/factories/home";
import type { AttentionKey } from "@/types/home";

import { attentionItems } from "./attentionItems";
import type { DashboardTranslate } from "./useDashboardIntl";

const intl = createIntl({
  locale: "en",
  messages: enMessages as Record<string, string>,
  onError: (err) => { throw err; },
});
const t: DashboardTranslate = (id, defaultMessage, values) =>
  intl.formatMessage({ id: `dashboard.${id}`, defaultMessage }, values);

const quiet = { emailUnverified: false };
const flag = (key: AttentionKey, count = 1) => ({ key, count });

describe("attentionItems", () => {
  it("is empty for a healthy account with nothing flagged", () => {
    expect(attentionItems(homeAttention(), quiet, t)).toEqual([]);
  });

  it("asks an account-less user to connect one", () => {
    const [row] = attentionItems(homeAttention({ accounts: [] }), quiet, t);
    expect(row).toMatchObject({
      key: "connect_account",
      title: "Connect your first channel",
      actionLabel: "Connect",
      action: { kind: "connect" },
    });
  });

  it("reads a hand-built attention payload", () => {
    const read = {
      accounts: [
        { connectionId: "x1", platform: "x", handle: "v", displayName: null, avatarUrl: null,
          needsReconnect: true, reconnectReason: "expired" as const, suspended: false, processingStatus: "completed" },
      ],
      scopeConnectionId: null,
      attention: [flag("reconnect")],
      failedReplies: [],
      staleStyles: [],
      unansweredComments: [],
    };
    expect(attentionItems(read, quiet, t).map((r) => r.id)).toEqual(["reconnect:x1"]);
  });

  it("puts the unverified email first, even before the strip loads", () => {
    const [row] = attentionItems(null, { ...quiet, emailUnverified: true }, t);
    expect(row).toMatchObject({ key: "email_unverified", action: { kind: "resend" }, actionLabel: "Resend" });
  });

  it("orders rows: email, reconnect, paused, failed posts, failed replies, reminders, import", () => {
    const read = homeAttention({
      accounts: [
        homeAccount({ connectionId: "x1", handle: "a", needsReconnect: true, reconnectReason: "reauth" }),
        homeAccount({ connectionId: "t1", platform: "threads", handle: "b", processingStatus: "error" }),
      ],
      failedReplies: [{ connectionId: "x1", handle: "a", platform: "x", count: 2 }],
      attention: [
        flag("overdue_reminders", 3), flag("failed_replies", 2),
        flag("failed_posts", 2), flag("suspended_accounts"), flag("reconnect"),
      ],
    });
    const keys = attentionItems(read, { ...quiet, emailUnverified: true }, t).map((r) => r.key);
    expect(keys).toEqual([
      "email_unverified", "reconnect", "suspended_accounts", "failed_posts", "failed_replies",
      "overdue_reminders", "import_failed",
    ]);
  });

  it("names the account and reconnects in place", () => {
    const read = homeAttention({
      accounts: [homeAccount({ handle: "janet", needsReconnect: true, reconnectReason: "revoked" })],
      attention: [flag("reconnect")],
    });
    const [row] = attentionItems(read, quiet, t);
    expect(row.title).toBe("Reconnect @janet to keep publishing");
    expect(row.reason).toBe("Access was revoked on X. Posts due to auto-publish before you reconnect will fail; retry them after.");
    expect(row.action).toEqual({ kind: "reconnect", platform: "x", connectionId: "x1" });
  });

  it("says due posts fail on an expired and an upgraded sign-in alike, never on a channel the plan suspends", () => {
    const reasons = (over: Parameters<typeof homeAccount>[0]) =>
      attentionItems(homeAttention({ accounts: [homeAccount({ needsReconnect: true, ...over })], attention: [flag("reconnect")] }), quiet, t)[0].reason;
    expect(reasons({ reconnectReason: "expired" })).toMatch(/^The authorization expired\. .*will fail/);
    expect(reasons({ reconnectReason: "reauth" })).toMatch(/^X sign-in was upgraded\. .*will fail/);
    expect(reasons({ reconnectReason: "expired", suspended: true })).toBe("The authorization expired.");
  });

  it("opens failed posts on the Failed tab, where they are", () => {
    const [row] = attentionItems(homeAttention({ attention: [flag("failed_posts", 2)] }), quiet, t);
    expect(row.action).toEqual({ kind: "href", href: "/calendar?view=list&status=failed" });
  });

  it("paused channels: one text true on every plan, and the way to what makes room", () => {
    const [row] = attentionItems(homeAttention({ attention: [flag("suspended_accounts")] }), quiet, t);
    expect(`${row.title} ${row.reason}`).not.toMatch(/paid|credits/);
    expect(row.action).toEqual({ kind: "href", href: "/settings/channels" });
  });

  it("yields no row for a key the backend did not send, whatever the roster says", () => {
    const read = homeAttention({
      accounts: [homeAccount({ needsReconnect: true })],
      failedReplies: [{ connectionId: "x1", handle: "tester", platform: "x", count: 1 }],
    });
    expect(attentionItems(read, quiet, t)).toEqual([]);
  });

  it("keeps rows to the scoped account", () => {
    const read = homeAttention({
      accounts: [
        homeAccount({ connectionId: "x1", needsReconnect: true }),
        homeAccount({ connectionId: "x2", handle: "other", needsReconnect: true }),
      ],
      scopeConnectionId: "x2",
      attention: [flag("reconnect")],
    });
    expect(attentionItems(read, quiet, t).map((r) => r.id)).toEqual(["reconnect:x2"]);
  });

  it("names a Bluesky account's failed replies on its own platform", () => {
    const read = homeAttention({
      failedReplies: [{ connectionId: "b1", handle: null, platform: "bluesky", count: 2 }],
      attention: [flag("failed_replies", 2)],
    });
    const [row] = attentionItems(read, quiet, t);
    expect(row.platform).toBe("bluesky");
    expect(row.title).toBe("2 replies to Bluesky couldn’t send");
    expect(row.action).toEqual({ kind: "href", href: "/accounts/b1/data?tab=received_replies&answer=failed" });
  });

  it("one row per channel with comments waiting: its click starts a chat asking to answer them", () => {
    const read = homeAttention({
      accounts: [
        homeAccount({ connectionId: "b1", platform: "bluesky", handle: "me.bsky.social" }),
        homeAccount({ connectionId: "x1", platform: "x", handle: "tester" }),
      ],
      unansweredComments: [{ connectionId: "b1", count: 5 }, { connectionId: "x1", count: 0 }, { connectionId: "gone", count: 2 }],
      attention: [flag("unanswered_comments", 5)],
    });
    const rows = attentionItems(read, quiet, t);
    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({
      id: "unanswered_comments:b1",
      key: "unanswered_comments",
      tone: "waiting",
      platform: "bluesky",
      title: "5 comments without a reply · @me.bsky.social",
      actionLabel: "Reply",
      action: { kind: "chat", connectionId: "b1", message: "Answer the new comments on @me.bsky.social" },
    });
    // No key from the backend, no row, whatever the counts say.
    expect(attentionItems(homeAttention({ ...read, attention: [] }), quiet, t)).toEqual([]);
  });

  it("opens the failed replies filtered to what failed", () => {
    const read = homeAttention({
      failedReplies: [{ connectionId: "x1", handle: "tester", platform: "x", count: 1 }],
      attention: [flag("failed_replies")],
    });
    const [row] = attentionItems(read, quiet, t);
    expect(row.title).toBe("1 reply to @tester couldn’t send");
    expect(row.action).toEqual({ kind: "href", href: "/accounts/x1/data?tab=received_replies&answer=failed" });
  });

  it("names each account whose writing profile is 30+ days old and opens its AI profile", () => {
    const read = homeAttention({
      staleStyles: [
        { connectionId: "t1", handle: "writer", platform: "threads", refreshedAt: "2026-09-01T10:00:00Z" },
      ],
      attention: [flag("stale_style")],
    });
    const [row] = attentionItems(read, quiet, t);
    expect(row).toMatchObject({
      id: "stale_style:t1",
      tone: "waiting",
      platform: "threads",
      title: "@writer’s writing profile was last updated 30+ days ago",
      actionLabel: "Refresh",
      action: { kind: "href", href: "/accounts/t1" },
    });
  });

  it("shows no style row without the backend's key (the switch off sends none)", () => {
    const read = homeAttention({
      staleStyles: [
        { connectionId: "t1", handle: "writer", platform: "threads", refreshedAt: "2026-09-01T10:00:00Z" },
      ],
    });
    expect(attentionItems(read, quiet, t)).toEqual([]);
  });

  it("leaves a paused or reconnect-needing account off the import-failed row", () => {
    const read = homeAttention({
      accounts: [
        homeAccount({ connectionId: "x1", processingStatus: "error", suspended: true }),
        homeAccount({ connectionId: "x2", processingStatus: "error", needsReconnect: true }),
        homeAccount({ connectionId: "x3", handle: "broken", processingStatus: "error" }),
      ],
    });
    const rows = attentionItems(read, quiet, t);
    expect(rows.map((r) => r.id)).toEqual(["import_failed:x3"]);
    expect(rows[0].title).toBe("Couldn’t load @broken’s data");
  });
});

describe("attentionItems platform", () => {
  it("carries the account's platform on account rows, and none on plan-wide ones", () => {
    const read = homeAttention({
      accounts: [
        homeAccount({ connectionId: "b1", platform: "bluesky", handle: "v.bsky.social", needsReconnect: true }),
        homeAccount({ connectionId: "x1", platform: "x", handle: "v", needsReconnect: true }),
      ],
      attention: [flag("reconnect"), flag("failed_posts", 2)],
    });
    const rows = attentionItems(read, { ...quiet, emailUnverified: true }, t);
    expect(rows.map((r) => [r.key, r.platform])).toEqual([
      ["email_unverified", undefined],
      ["reconnect", "bluesky"],
      ["reconnect", "x"],
      ["failed_posts", undefined],
    ]);
  });
});
