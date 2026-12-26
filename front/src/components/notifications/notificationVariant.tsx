"use client";

import {
  AlertTriangle,
  Bell,
  Bot,
  Rss,
  type LucideIcon,
} from "lucide-react";
import type { IntlShape } from "react-intl";

import { postsListPostUrl, postsListUrl, upgradeLegacyPostsListPath } from "@/lib/postsListUrl";
import type { Notification } from "@/types/notification";

import { notificationCopy } from "./notificationCopy";
import { saleVariant } from "@/components/notifications/saleVariant";

export interface Variant {
  icon: LucideIcon;
  iconClass: string;
  href: string | null;
  body: string | null;
  /**
   * A second, smaller destination for rows whose main CTA goes somewhere else.
   * A publish failure caused by a dead token sends the user to /accounts, so
   * without this the row offers no way back to the post that failed.
   */
  secondary?: { href: string; label: string; external?: boolean } | null;
}

/**
 * The row's own `data.cta`, accepted only as a same-origin path: one leading
 * slash, then characters legal in a path/query. A scheme, a protocol-relative
 * "//host" or a backslash is rejected, so a bad or tampered row can never turn
 * the row into an off-origin link. Mirrors `_stored_cta_path` in
 * back/app/tasks/telegram_send.py.
 */
const CTA_PATH_RE = /^\/[A-Za-z0-9/_\-.~%?&=+,:@#]*$/;

export function safePath(raw: unknown): string | null {
  if (typeof raw !== "string") return null;
  const path = raw.trim();
  if (path.startsWith("//") || path.length > 300) return null;
  if (!CTA_PATH_RE.test(path)) return null;
  // Notification rows outlive route renames: an old saved post CTA (`/drafts…`,
  // `/posts…`) goes straight to the posts list, without the 308 hop.
  return upgradeLegacyPostsListPath(path);
}

export function storedPath(data: Notification["data"]): string | null {
  return safePath(data?.cta);
}

/**
 * Hosts an `external_url` may point at, and the platform each one is. The CTA
 * of every row stays same-origin (`safePath`); this is the one exception — the
 * permalink of a post an AI app published on X, Threads, Bluesky or LinkedIn, so
 * the user can see what went out in their name. The platform names the link
 * ("View on Threads").
 *
 * Mirrors `_EXTERNAL_URL_PLATFORMS` / `_stored_external_url` in
 * back/app/tasks/telegram_message.py and `PERMALINK_PLATFORMS` in
 * back/app/services/publish/notify.py (`test_external_url_host_maps_mirror`
 * holds the three equal). Three copies on purpose: each is the last check
 * before a user can tap it.
 */
export type ExternalPlatform = "x" | "threads" | "bluesky" | "linkedin";

export const EXTERNAL_URL_PLATFORMS: Readonly<Record<string, ExternalPlatform>> = {
  "x.com": "x",
  "www.x.com": "x",
  "twitter.com": "x",
  "www.twitter.com": "x",
  "threads.com": "threads",
  "www.threads.com": "threads",
  "threads.net": "threads",
  "www.threads.net": "threads",
  "bsky.app": "bluesky",
  "linkedin.com": "linkedin",
  "www.linkedin.com": "linkedin",
};

/**
 * A stored `data.external_url` and its platform, or null unless it is an https
 * permalink on one of `EXTERNAL_URL_PLATFORMS`' exact hosts. Parsed rather than
 * pattern-matched, so `https://x.com@evil.tld/1`, `https://x.com.evil.tld/1`,
 * `https://threads.com.evil.io/1` and `https://notx.com/1` are all rejected on
 * the host the browser would actually resolve.
 */
export function externalLink(
  raw: unknown,
): { href: string; platform: ExternalPlatform } | null {
  if (typeof raw !== "string") return null;
  const value = raw.trim();
  if (!value || value.length > 300) return null;
  let parsed: URL;
  try {
    parsed = new URL(value);
  } catch {
    return null;
  }
  if (parsed.protocol !== "https:") return null;
  const host = parsed.hostname.toLowerCase();
  if (!Object.prototype.hasOwnProperty.call(EXTERNAL_URL_PLATFORMS, host)) return null;
  return { href: value, platform: EXTERNAL_URL_PLATFORMS[host] };
}

/**
 * The row's title, body and destinations in the viewer's locale. Title and body
 * come from the row's structured copy (`notificationCopy`) when it carries one,
 * else from the stored English text.
 */
export function getVariant(n: Notification, intl: IntlShape): Variant & { title: string } {
  const variant = typeVariant(n, intl);
  const copy = notificationCopy(n, intl);
  return copy
    ? { ...variant, title: copy.title, body: copy.body }
    : { ...variant, title: n.title };
}

function typeVariant(n: Notification, intl: IntlShape): Variant {
  // A row about plans, credits or payments: the edition that sells them draws it.
  const sale = saleVariant(n, storedPath(n.data));
  if (sale) return sale;
  switch (n.type) {
    case "scheduled_reminder": {
      // A reminder-mode post that went overdue. The producer stores the day it
      // was due (/calendar?date=YYYY-MM-DD); a bare /calendar opens whatever
      // view the user last used, which is rarely that day. Bell + amber mirrors
      // the post's "Overdue" badge.
      return {
        icon: Bell,
        iconClass: "text-wait-text",
        href: storedPath(n.data) ?? "/calendar",
        body: n.body,
      };
    }
    case "post_failed": {
      // The producer stores a deep link — the exact post to fix and republish,
      // or /accounts when the token died. The posts list is the fallback.
      const href = storedPath(n.data) ?? postsListUrl();
      const data = (n.data ?? {}) as { secondary_cta?: unknown; post_id?: unknown };
      const postId = typeof data.post_id === "string" ? data.post_id : null;
      // When the row leads to /accounts, the post itself is the second path.
      // No `status=`: the tab baked in at failure time was wrong as soon as the
      // post moved (archived / session posts have no Scheduled tab), so the
      // posts page resolves the tab from the id — same as the producer's own
      // `_post_cta_path`.
      const secondaryHref =
        safePath(data.secondary_cta) ??
        (postId ? postsListPostUrl(postId) : null);
      return {
        icon: AlertTriangle,
        iconClass: "text-block-text",
        href,
        body: n.body,
        secondary:
          secondaryHref && secondaryHref !== href
            ? {
                href: secondaryHref,
                label: intl.formatMessage({ id: "notifications.open_post", defaultMessage: "Open post" }),
              }
            : null,
      };
    }
    case "auto_run_issue":
      // A scheduled run failed (token/run error). The deep link points at the
      // fix; without one, the channels.
      return {
        icon: AlertTriangle,
        iconClass: "text-wait-text",
        href: storedPath(n.data) ?? "/settings/channels",
        body: n.body,
      };
    case "feed_draft":
      // A feed item became a draft: the deep link opens it in the posts list.
      return {
        icon: Rss,
        iconClass: "text-run-text",
        href: storedPath(n.data) ?? postsListUrl(),
        body: n.body,
      };
    case "feed_paused":
      // Feeds paused (out of credits, or one feed failing): amber, it needs the
      // user — buying credits or fixing the feed.
      return {
        icon: AlertTriangle,
        iconClass: "text-wait-text",
        href: storedPath(n.data) ?? "/settings/feeds",
        body: n.body,
      };
    case "repeat_paused":
      // A series' copy could not be scheduled, so the series waits: the deep
      // link opens that draft in the posts list.
      return {
        icon: AlertTriangle,
        iconClass: "text-wait-text",
        href: storedPath(n.data) ?? postsListUrl(),
        body: n.body,
      };
    case "mcp_publish": {
      // An AI app published through the MCP connector. Every such delivery
      // notifies — that visibility is one of the controls the publish handshake
      // rests on, so this row has to lead somewhere useful: the post itself
      // inside Postory, with the live post (X, Threads or Bluesky) as a second,
      // clearly external link.
      const href = storedPath(n.data) ?? postsListUrl();
      const permalink = externalLink(
        (n.data as { external_url?: unknown } | null)?.external_url,
      );
      return {
        // The app's accent, not success-green: a publish by an AI app is
        // news, not a verdict.
        icon: Bot,
        iconClass: "text-spot-text",
        href,
        body: n.body,
        secondary: permalink
          ? {
              href: permalink.href,
              label:
                permalink.platform === "threads"
                  ? intl.formatMessage({ id: "notifications.view_on_threads", defaultMessage: "View on Threads" })
                  : permalink.platform === "bluesky"
                    ? intl.formatMessage({ id: "notifications.view_on_bluesky", defaultMessage: "View on Bluesky" })
                    : permalink.platform === "linkedin"
                      ? intl.formatMessage({ id: "notifications.view_on_linkedin", defaultMessage: "View on LinkedIn" })
                      : intl.formatMessage({ id: "notifications.view_on_x", defaultMessage: "View on X" }),
              external: true,
            }
          : null,
      };
    }
    case "mcp_approval_pending":
      // An AI app is waiting on a decision in the browser, and the proposal
      // lives ten minutes — amber like the other row that needs the user, Bot
      // like the rest of the MCP family. The producer stores the approval
      // screen for this exact proposal; /ai-apps is the fallback, where the
      // banner lists whatever is still waiting.
      return {
        icon: Bot,
        iconClass: "text-wait-text",
        href: storedPath(n.data) ?? "/settings/ai-apps",
        body: n.body,
      };
    case "mcp_schedule_skipped":
      // A delivery an AI app had queued did not go out (the app was
      // disconnected, or AI access was paused). The calendar is where the
      // user re-times or publishes it themselves.
      return {
        icon: AlertTriangle,
        iconClass: "text-wait-text",
        href: storedPath(n.data) ?? "/calendar",
        body: n.body,
      };
    case "webhook_turned_off":
      // A webhook turned itself off after three days of failed deliveries:
      // amber, it needs the user; the Webhooks tab is where they turn it on.
      return {
        icon: AlertTriangle,
        iconClass: "text-wait-text",
        href: storedPath(n.data) ?? "/settings/webhooks",
        body: n.body,
      };
    default:
      return {
        icon: Bell,
        iconClass: "text-muted-foreground",
        href: null,
        body: n.body,
      };
  }
}
