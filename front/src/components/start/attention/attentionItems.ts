import { atHandle, platformName } from "@/lib/platformNames";
import { postsListUrl } from "@/lib/postsListUrl";
import type { AttentionKey, HomeAttentionAccount, HomeAttentionRead } from "@/types/home";

import type { DashboardTranslate } from "./useDashboardIntl";

/** `broken` = something stopped working; `waiting` = the next move is the user's. */
export type AttentionTone = "broken" | "waiting";

export type AttentionAction =
  | { kind: "href"; href: string }
  /** Opens the platform's connect flow in place — the backend upgrades the row. */
  | { kind: "reconnect"; platform: string; authVariant?: string | null }
  /** Re-sends the verification email inline. */
  | { kind: "resend" }
  /** Opens the connect-accounts dialog in place (no account yet). */
  | { kind: "connect" }
  /** Starts a Home chat on that channel with `message` as its first turn. */
  | { kind: "chat"; message: string; connectionId: string };

export type AttentionItemKey = AttentionKey | "email_unverified" | "connect_account" | "import_failed";

export interface AttentionItem {
  /** Stable React key: the attention key, plus the account or case it is about. */
  id: string;
  key: AttentionItemKey;
  tone: AttentionTone;
  title: string;
  reason: string;
  actionLabel: string;
  action: AttentionAction;
  /**
   * The platform of the one account or connection the row is about — its lead
   * tile shows that platform's glyph. Absent on rows about no single account
   * (the email, a plan-wide count).
   */
  platform?: string;
}

interface AttentionOptions {
  /** `!user.is_email_verified` — the one row that needs no attention read. */
  emailUnverified: boolean;
  /** Mail to that address bounced and it can be changed: resending would reach nothing. */
  emailBounced?: boolean;
}

/**
 * Import failed, and nothing bigger is wrong: a paused or reconnect-needing
 * account shows that row instead (the ConnectorCard chip order: suspended >
 * reconnect > error).
 */
function importFailed(a: HomeAttentionAccount): boolean {
  return !a.suspended && !a.needsReconnect && a.processingStatus === "error";
}

/**
 * The start page's "needs attention" rows, in the order the user should act
 * on them: the email, the first account, what stopped publishing, what
 * failed, what waits on them, an old writing profile, and finally a failed import.
 *
 * The backend decides WHETHER a class of problem exists (its `attention`
 * keys, already scoped); this turns each into rows — one per account where a
 * row names an account — with copy, tone and action. A key the backend did not
 * send yields no row even if the roster would suggest one, so a count and
 * this list can never disagree. Two rows are the front's own: the unverified
 * email (no read is possible before it) and no account at all.
 */
export function attentionItems(
  summary: HomeAttentionRead | null,
  opts: AttentionOptions,
  t: DashboardTranslate,
): AttentionItem[] {
  const items: AttentionItem[] = [];

  if (opts.emailUnverified && opts.emailBounced) {
    items.push({
      id: "email_unverified",
      key: "email_unverified",
      tone: "waiting",
      title: t("attention.email.title", "Verify your email"),
      reason: t("attention.email.bounced", "Our link bounced: that mailbox doesn’t exist."),
      actionLabel: t("attention.email.fix", "Fix it"),
      action: { kind: "href", href: "/app" },
    });
  } else if (opts.emailUnverified) {
    items.push({
      id: "email_unverified",
      key: "email_unverified",
      tone: "waiting",
      title: t("attention.email.title", "Verify your email"),
      reason: t(
        "attention.email.reason",
        "Check your inbox for the link — some features stay locked until then.",
      ),
      actionLabel: t("attention.email.action", "Resend"),
      action: { kind: "resend" },
    });
  }

  if (!summary) return items;

  // Writing needs no account; publishing and scheduling do. In view mode its button
  // opens the plans (`usePlanGatedOpen`).
  if (summary.accounts.length === 0) {
    items.push({
      id: "connect_account",
      key: "connect_account",
      tone: "waiting",
      title: t("attention.connect.title", "Connect your first channel"),
      reason: t(
        "attention.connect.reason",
        "Write without one — connect a channel to publish and schedule.",
      ),
      actionLabel: t("attention.connect.action", "Connect"),
      action: { kind: "connect" },
    });
  }

  const has = (key: AttentionKey) => summary.attention.find((a) => a.key === key);
  const scope = summary.scopeConnectionId;
  const inScope = (a: HomeAttentionAccount) => scope == null || a.connectionId === scope;
  const accounts = summary.accounts.filter(inScope);

  if (has("reconnect")) {
    for (const a of accounts.filter((acc) => acc.needsReconnect)) {
      const why =
        a.reconnectReason === "reauth"
          ? t("attention.reconnect.why_reauth", "X sign-in was upgraded.")
          : a.reconnectReason === "revoked"
            ? t("attention.reconnect.revoked", "Access was revoked on {platform}.", {
                platform: platformName(a.platform),
              })
            : t("attention.reconnect.why_expired", "The authorization expired.");
      // A due post on a dead channel fails, it never waits (`dead_connection_deliveries.py`);
      // one the plan suspends is held whatever its token.
      const reason = a.suspended
        ? why
        : `${why} ${t("attention.reconnect.due_fail", "Posts due to auto-publish before you reconnect will fail; retry them after.")}`;
      items.push({
        id: `reconnect:${a.connectionId}`,
        key: "reconnect",
        tone: "broken",
        platform: a.platform,
        title: t("attention.reconnect.heading", "Reconnect {handle} to keep publishing", {
          handle: atHandle(a.handle, a.platform),
        }),
        reason,
        actionLabel: t("attention.reconnect.action", "Reconnect"),
        action: { kind: "reconnect", platform: a.platform, authVariant: a.authVariant },
      });
    }
  }

  const suspended = has("suspended_accounts");
  if (suspended) {
    items.push({
      id: "suspended_accounts",
      key: "suspended_accounts",
      tone: "waiting",
      title: t(
        "attention.suspended.title",
        "{count, plural, one {# channel paused} other {# channels paused}}",
        { count: suspended.count },
      ),
      reason: t(
        "attention.suspended.reason_room",
        "You have more channels connected than you have room for.",
      ),
      actionLabel: t("attention.review", "Review"),
      // It opens what makes room on this account: the trial's end, a bigger plan, or the paid channels.
      action: { kind: "href", href: "/settings/channels?buy-slot=1" },
    });
  }

  const failed = has("failed_posts");
  if (failed) {
    items.push({
      id: "failed_posts",
      key: "failed_posts",
      tone: "broken",
      title: t(
        "attention.failed_posts.title",
        "{count, plural, one {# scheduled post failed} other {# scheduled posts failed}}",
        { count: failed.count },
      ),
      reason: t("attention.failed_posts.reason", "In the last 7 days. Open it to see why and retry."),
      actionLabel: t("attention.review", "Review"),
      action: { kind: "href", href: postsListUrl({ status: "failed" }) },
    });
  }

  if (has("failed_replies")) {
    for (const f of summary.failedReplies) {
      if (f.count <= 0) continue;
      items.push({
        id: `failed_replies:${f.connectionId}`,
        key: "failed_replies",
        tone: "broken",
        // X, Threads or Bluesky (the handle falls back to the platform's name).
        platform: f.platform,
        title: t(
          "attention.failed_replies.title",
          "{count, plural, one {# reply} other {# replies}} to {handle} couldn’t send",
          { count: f.count, handle: atHandle(f.handle, f.platform) },
        ),
        reason: t("attention.failed_replies.reason", "Open them to edit and send again."),
        actionLabel: t("attention.review", "Review"),
        action: {
          kind: "href",
          href: `/accounts/${f.connectionId}/data?tab=received_replies&answer=failed`,
        },
      });
    }
  }

  const overdue = has("overdue_reminders");
  if (overdue) {
    items.push({
      id: "overdue_reminders",
      key: "overdue_reminders",
      tone: "waiting",
      title: t(
        "attention.overdue.title",
        "{count, plural, one {# reminder} other {# reminders}} waiting to be posted",
        { count: overdue.count },
      ),
      reason: t("attention.overdue.reason", "Their time has passed — post them by hand or skip them."),
      actionLabel: t("attention.review", "Review"),
      action: { kind: "href", href: postsListUrl({ status: "scheduled" }) },
    });
  }

  // Counted from the channel's cached data, never refreshed for the strip.
  // The click starts a chat that asks the agent to answer them; nothing reads its words.
  if (has("unanswered_comments")) {
    for (const u of summary.unansweredComments) {
      const account = summary.accounts.find((a) => a.connectionId === u.connectionId);
      if (u.count <= 0 || !account || !inScope(account)) continue;
      const handle = atHandle(account.handle, account.platform);
      items.push({
        id: `unanswered_comments:${u.connectionId}`,
        key: "unanswered_comments",
        tone: "waiting",
        platform: account.platform,
        title: t(
          "attention.unanswered_comments.title",
          "{count, plural, one {# comment} other {# comments}} without a reply · {handle}",
          { count: u.count, handle },
        ),
        reason: t("attention.unanswered_comments.reason", "The agent drafts the replies; you send them."),
        actionLabel: t("attention.unanswered_comments.action", "Reply"),
        action: {
          kind: "chat",
          connectionId: u.connectionId,
          message: t("attention.unanswered_comments.request", "Answer the new comments on {handle}", { handle }),
        },
      });
    }
  }

  // Nothing rebuilds a writing profile on a timer: the account's AI-profile tab refreshes it.
  if (has("stale_style")) {
    for (const s of summary.staleStyles) {
      items.push({
        id: `stale_style:${s.connectionId}`,
        key: "stale_style",
        tone: "waiting",
        platform: s.platform,
        title: t("attention.stale_style.title", "{handle}’s writing profile was last updated 30+ days ago", {
          handle: atHandle(s.handle, s.platform),
        }),
        reason: t("attention.stale_style.reason", "Refresh it in the channel’s settings."),
        actionLabel: t("attention.stale_style.action", "Refresh"),
        action: { kind: "href", href: `/accounts/${s.connectionId}` },
      });
    }
  }

  // Frontend-only: the import state is on the roster, and `importFailed`
  // keeps an account with a bigger problem (paused, reconnect) off this row.
  for (const a of accounts.filter(importFailed)) {
    items.push({
      id: `import_failed:${a.connectionId}`,
      key: "import_failed",
      tone: "broken",
      platform: a.platform,
      title: t("attention.import_failed.title", "Couldn’t load {handle}’s data", {
        handle: atHandle(a.handle, a.platform),
      }),
      reason: t("attention.import_failed.reason", "The first data refresh didn’t finish."),
      actionLabel: t("attention.retry", "Retry"),
      action: { kind: "href", href: "/settings/channels" },
    });
  }

  return items;
}
