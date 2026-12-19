"use client";

import { useIntl } from "react-intl";
import { CornerDownRight } from "lucide-react";
import type { McpActivityEvent } from "@/services/mcp";

type Reply = NonNullable<McpActivityEvent["replies"]>[number];

/**
 * The backend's outcome words (`services/mcp_activity_replies.py`) are the
 * product's own `post_status.*` vocabulary, so the row reuses those labels.
 * Literal ids for the locale checker (`locales/callSites.test.ts`).
 */
const OUTCOME_LABEL: Record<string, string> = {
  scheduled: "post_status.scheduled",
  reminded: "post_status.reminded",
  posting: "post_status.posting",
  posted: "post_status.posted",
  cancelled: "post_status.cancelled",
  error: "post_status.error",
  skipped: "post_status.skipped",
};

/** The account-data tab where a reply and its answer live. */
export function accountDataHref(replies: Reply[] | null | undefined): string | null {
  const connectionId = replies?.find(reply => reply.connection_id)?.connection_id;
  return connectionId ? `/accounts/${encodeURIComponent(connectionId)}/data?tab=received_replies` : null;
}

/**
 * One line per reply an `answer_replies` call sent or queued: who it answered,
 * what it said (clipped server-side) and where it stands now. The words are
 * joined at read time from the posts themselves — the audit row stores ids only.
 */
export function McpActivityReplies({ replies }: { replies: Reply[] }) {
  const intl = useIntl();
  const f = (id: string) => intl.formatMessage({ id });
  if (!replies.length) return null;
  return (
    <ul className="mt-2 space-y-1.5" data-testid="mcp-activity-replies">
      {replies.map(reply => {
        const label = reply.outcome && OUTCOME_LABEL[reply.outcome];
        // The answer's own page on X, Threads or Bluesky; a row
        // from before the URL was carried is an X answer, linked by its id.
        const href =
          reply.platform_post_url ??
          (reply.platform_post_id ? `https://x.com/i/web/status/${encodeURIComponent(reply.platform_post_id)}` : null);
        return (
          <li key={reply.slot} className="flex min-w-0 items-start gap-1.5 text-xs text-muted-foreground">
            <CornerDownRight className="mt-0.5 size-3.5 shrink-0" />
            <span className="min-w-0 flex-1">
              {reply.handle && <span className="font-medium text-foreground">@{reply.handle}</span>}
              {reply.handle && reply.text && " — "}
              {reply.text && <span className="break-words">“{reply.text}”</span>}
              {label && <span> · {f(label)}</span>}
              {reply.outcome === "scheduled" && reply.scheduled_at && (
                <span> · <time dateTime={reply.scheduled_at}>{intl.formatDate(reply.scheduled_at, { dateStyle: "medium", timeStyle: "short" })}</time></span>
              )}
              {href && (
                <>
                  {" · "}
                  {/* Inside a `<summary>`: stop the click from toggling the row. */}
                  <a
                    href={href}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-spot-text hover:underline"
                    onClick={click => click.stopPropagation()}
                  >
                    {f("mcp.activity.view_answer")}
                  </a>
                </>
              )}
            </span>
          </li>
        );
      })}
    </ul>
  );
}
