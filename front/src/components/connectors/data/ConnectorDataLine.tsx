"use client";

import { useState } from "react";
import { AlertTriangle } from "lucide-react";
import { useIntl } from "react-intl";

import { cn } from "@/lib/utils";
import type { ConnectorDataSummary } from "@/types/accountData";

import { DATA_ACCENT_BG } from "./accountDataTheme";
import { runFailureReason } from "./dataRunLabels";
import { cardRefreshedLabel, shortDay } from "./refreshTime";

/**
 * The Account data row's description on the channel card, from
 * `connection.data_summary` (`GET /api/accounts` fills every card from one
 * aggregate, so a per-card request here would be a request per card):
 * `312 posts · Data refreshed Nov 21, 2:32 PM`, the live refresh while one
 * runs, the amber note when the last run failed (it used to
 * name the next automatic update, which no longer exists).
 */

export interface ConnectorDataLineProps {
  summary: ConnectorDataSummary | null | undefined;
  className?: string;
}

export function ConnectorDataLine({ summary, className }: ConnectorDataLineProps) {
  const intl = useIntl();
  const [now] = useState(() => Date.now());
  if (!summary) return null;

  const { active_run: activeRun } = summary;

  if (activeRun) {
    return (
      <span
        data-testid="connector-data-line"
        data-state="running"
        className={cn("flex items-center gap-1.5 text-xs tabular-nums text-foreground-secondary", className)}
      >
        <span aria-hidden className="relative flex size-1.5 shrink-0">
          <span className={cn("absolute inline-flex size-full animate-ping rounded-full opacity-60", DATA_ACCENT_BG)} />
          <span className={cn("relative inline-flex size-1.5 rounded-full", DATA_ACCENT_BG)} />
        </span>
        {activeRun.kind === "voice" || activeRun.kind === "voice_refresh"
          ? intl.formatMessage({ id: "connectors.data_line.refreshing_voice", defaultMessage: "Refreshing writing profile" })
          : intl.formatMessage({ id: "connectors.data_line.refreshing", defaultMessage: "Refreshing data" })}
      </span>
    );
  }

  const lastFailed = summary.last_status === "failed";
  // WHY it failed, from the digest's own copy of the last run's error: a code we
  // know gives our words, anything else the user-safe sentence the server wrote.
  const reason = lastFailed
    ? runFailureReason(intl, summary.last_error_code, summary.last_error_message)
    : null;
  const posts =
    summary.posts > 0
      ? intl.formatMessage(
          {
            id: "connectors.data_line.posts",
            defaultMessage: "{posts, plural, one {{postsText} post} other {{postsText} posts}}",
          },
          { posts: summary.posts, postsText: intl.formatNumber(summary.posts) },
        )
      : null;
  // Posts held from before refreshes existed are data, dated by the run that fetched them.
  const refreshed = summary.refreshed_at
    ? cardRefreshedLabel(intl, summary.refreshed_at, now)
    : summary.posts > 0 && summary.data_from
      ? intl.formatMessage(
          { id: "connectors.refresh.data_from", defaultMessage: "Data from {date}" },
          { date: shortDay(intl, summary.data_from, now) },
        )
      : summary.posts > 0
      ? intl.formatMessage({ id: "connectors.refresh.never_refreshed", defaultMessage: "Not refreshed yet" })
      : intl.formatMessage({ id: "connectors.data_line.empty", defaultMessage: "No data yet" });

  return (
    <span
      data-testid="connector-data-line"
      data-state={lastFailed ? "failed" : summary.refreshed_at ? "idle" : "empty"}
      className={cn(
        "block text-xs leading-relaxed tabular-nums",
        lastFailed ? "text-wait-text" : "text-muted-foreground",
        className,
      )}
    >
      {lastFailed && (
        <>
          <AlertTriangle className="inline size-3 shrink-0 align-[-1px]" aria-hidden />{" "}
          {intl.formatMessage({ id: "connectors.data_line.last_refresh_failed", defaultMessage: "Last refresh failed" })}
          {reason && ` · ${reason}`}
          {" · "}
        </>
      )}
      {posts && `${posts} · `}
      <span suppressHydrationWarning>{refreshed}</span>
    </span>
  );
}
