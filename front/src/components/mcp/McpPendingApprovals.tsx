"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useIntl } from "react-intl";
import { Clock } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  listPendingApprovals,
  type McpPendingApproval,
} from "@/services/mcp";
import { NOTIFICATIONS_CHANGED_EVENT } from "@/types/notification";

import { resolveClient } from "./clientIdentity";

/**
 * "Waiting for your approval" — the browser-approval proposals an AI app has
 * minted and nobody has decided yet, above the AI apps page's tabs.
 *
 * Three rules this banner exists to keep:
 *
 * - **No post text, ever.** `GET /api/mcp/approvals` does not carry it
 *   (`publish/approval_notify.describe`), and nothing here asks for it: what is
 *   waiting is said in one sentence and the approval screen shows the content.
 * - **`client_name` is self-declared** by whatever app registered itself, so it
 *   is rendered as plain text, capped, with its whitespace collapsed, and never
 *   as a logo or markup. An app with no name is "An AI app".
 * - **A proposal lives 10 minutes** (`mcp/confirm_store.CONFIRM_TTL_SECONDS`).
 *   The row counts down and removes itself at zero rather than offering a
 *   Review button that can only land on "expired".
 *
 * Polling is 30 s and skipped while the tab is hidden — a backgrounded page
 * does not need to know, and the refetch on focus catches it up the moment the
 * user comes back. A decision taken on the approval screen fires
 * `NOTIFICATIONS_CHANGED_EVENT`, which is what clears the row immediately
 * instead of up to 30 s later.
 */
const POLL_MS = 30_000;
/** Same ceiling the backend puts on a self-declared handle in this payload. */
const NAME_MAX = 60;

/** The proposal's deadline in ms, or null if it has none we can read. */
function deadline(item: McpPendingApproval): number | null {
  if (!item.expires_at) return null;
  const at = Date.parse(item.expires_at);
  return Number.isNaN(at) ? null : at;
}

/** m:ss, floored at 0:00. */
function countdown(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000));
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
}

export function McpPendingApprovals() {
  const intl = useIntl();
  const [items, setItems] = useState<McpPendingApproval[]>([]);
  const [now, setNow] = useState(() => Date.now());

  const load = useCallback(() => {
    listPendingApprovals()
      .then((data) => setItems(data.items))
      .catch(() => {
        // A failed poll keeps whatever is on screen. Nothing here is
        // actionable on a transient 503, and a toast on a 30 s timer would be
        // a loop; the next tick either recovers or the rows expire on their
        // own countdown.
      });
  }, []);

  useEffect(() => {
    const refresh = () => {
      if (!document.hidden) load();
    };
    refresh();
    const timer = setInterval(refresh, POLL_MS);
    window.addEventListener("focus", refresh);
    document.addEventListener("visibilitychange", refresh);
    window.addEventListener(NOTIFICATIONS_CHANGED_EVENT, load);
    return () => {
      clearInterval(timer);
      window.removeEventListener("focus", refresh);
      document.removeEventListener("visibilitychange", refresh);
      window.removeEventListener(NOTIFICATIONS_CHANGED_EVENT, load);
    };
  }, [load]);

  const live = items.filter((item) => {
    const at = deadline(item);
    return at === null || at > now;
  });
  const ticking = live.some((item) => deadline(item) !== null);

  useEffect(() => {
    if (!ticking) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [ticking]);

  if (live.length === 0) return null;

  const sentence = (item: McpPendingApproval): string => {
    const kind = item.client_kind === "api_key" ? item.client_kind : null;
    const name = (kind ? item.client_label : item.client_name) ?? "";
    const capped = name.replace(/\s+/g, " ").trim().slice(0, NAME_MAX);
    // A key reads "API key · n8n" in the viewer's language, never as an AI app.
    const client =
      (kind ? resolveClient({ kind, label: capped }, intl).label : capped) ||
      intl.formatMessage({
        id: "mcp.manage.waiting_app",
        defaultMessage: "An AI agent",
      });
    const account = item.account_handle
      ? `@${item.account_handle}`
      : intl.formatMessage({
          id: "mcp.manage.waiting_account",
          defaultMessage: "your channel",
        });
    if (item.kind === "publish") {
      return intl.formatMessage(
        {
          id: "mcp.manage.waiting_publish",
          defaultMessage: "{client} wants to publish a post to {account} now",
        },
        { client, account }
      );
    }
    // `bulk` is an `answer_replies` reply batch —
    // nothing else waits here as a batch; a schedule is never approved.
    return intl.formatMessage(
      {
        id: "mcp.manage.waiting_bulk",
        defaultMessage:
          "{client} wants to send {count, plural, one {# reply} other {# replies}} from {account}",
      },
      { client, account, count: item.count }
    );
  };

  return (
    <div
      className="mb-6 rounded-2xl border border-spot-text/40 border-t-2 border-t-spot-text bg-accent/[0.05] p-4"
      data-testid="mcp-pending-approvals"
    >
      <p className="flex items-center gap-2 text-sm font-medium">
        <Clock className="size-4 text-spot-text" aria-hidden="true" />
        {intl.formatMessage({
          id: "mcp.manage.waiting_title",
          defaultMessage: "Waiting for your approval",
        })}
      </p>
      <ul className="mt-3 flex flex-col gap-3">
        {live.map((item) => {
          const at = deadline(item);
          return (
            <li
              key={item.proposal_id}
              className="flex flex-wrap items-center justify-between gap-3"
              data-testid="mcp-pending-approval"
            >
              <div className="min-w-0">
                <p className="text-sm">{sentence(item)}</p>
                {at !== null && (
                  <p
                    className="mt-0.5 text-xs text-muted-foreground"
                    data-testid="mcp-pending-expires"
                  >
                    {intl.formatMessage(
                      {
                        id: "mcp.manage.waiting_expires",
                        defaultMessage: "Expires in {time}",
                      },
                      { time: countdown(at - now) }
                    )}
                  </p>
                )}
              </div>
              <Button asChild size="sm">
                <Link
                  href={`/ai-apps/approve?proposal=${encodeURIComponent(item.proposal_id)}`}
                >
                  {intl.formatMessage({
                    id: "mcp.manage.waiting_review",
                    defaultMessage: "Review",
                  })}
                </Link>
              </Button>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
