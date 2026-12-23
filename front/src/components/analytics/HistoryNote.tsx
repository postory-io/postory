"use client";

import { ChartLine, CircleDashed, History } from "lucide-react";
import { useIntl } from "react-intl";

import { FAINT } from "@/components/cards/cardStyles";
import { PUBLIC_ONLY_TEXT } from "@/components/connectors/data/publicOnlyText";
import { EmptyState } from "@/components/ui/empty-state";
import { cn } from "@/lib/utils";
import type { AnalyticsOverview } from "@/services/analytics";

import { historyStart, longDate, periodStartDay, unreadPosts } from "./analyticsFormat";

/**
 * What the daily history covers, said plainly: "History since Nov 3" when it
 * starts inside the period, and what adds days (refreshes) when there is none
 * yet. Nothing when the history reaches back past the period.
 */
export function HistoryNote({ overview }: { overview: AnalyticsOverview }) {
  const intl = useIntl();
  const since = historyStart(overview);
  if (since && since <= periodStartDay(overview)) return null;
  return (
    <p className={cn("flex items-start gap-2 text-[13px] leading-relaxed", FAINT)} data-testid="analytics-history-note">
      <History aria-hidden className="mt-0.5 size-4 shrink-0" />
      <span>
        {since
          ? intl.formatMessage(
              {
                id: "analytics.history.since",
                defaultMessage:
                  "History since {date}. Postory keeps a daily record from the day it first read this channel; days before that are not in the follower line.",
              },
              { date: longDate(intl, since) },
            )
          : intl.formatMessage({
              id: "analytics.history.not_yet",
              defaultMessage:
                "No daily history yet. It starts with this channel's next refresh; post totals below come from the posts Postory holds.",
            })}
      </span>
    </p>
  );
}

/** The period's posts with no numbers read yet, said beside the totals that leave them out. */
export function UnreadPostsNote({ overview }: { overview: AnalyticsOverview }) {
  const intl = useIntl();
  const count = unreadPosts(overview);
  if (count === 0) return null;
  return (
    <p className={cn("flex items-start gap-2 text-[13px] leading-relaxed", FAINT)} data-testid="analytics-unread-posts">
      <CircleDashed aria-hidden className="mt-0.5 size-4 shrink-0" />
      <span>
        {intl.formatMessage(
          {
            id: "analytics.unread_posts",
            defaultMessage:
              "{count, plural, one {# post in this period has no numbers yet and isn't counted below.} other {# posts in this period have no numbers yet and aren't counted below.}}",
          },
          { count },
        )}
      </span>
    </p>
  );
}

/** No reading and no post in the period: what fills the page (Refresh now above fills it). */
export function AnalyticsEmpty({ publicOnly = false }: { publicOnly?: boolean }) {
  const intl = useIntl();
  return (
    <EmptyState
      icon={ChartLine}
      data-testid="analytics-empty"
      title={
        publicOnly
          ? intl.formatMessage(PUBLIC_ONLY_TEXT.title)
          : intl.formatMessage({ id: "analytics.empty.title", defaultMessage: "No history yet" })
      }
      description={
        publicOnly
          ? intl.formatMessage(PUBLIC_ONLY_TEXT.hint)
          : intl.formatMessage({
              id: "analytics.empty.description",
              defaultMessage:
                "Analytics fills in as Postory refreshes this channel: each refresh adds a day of views, engagements and followers.",
            })
      }
    />
  );
}
