"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { ArrowLeft, ChartLine, Loader2, RefreshCw } from "lucide-react";
import { useIntl } from "react-intl";
import { Sparkline } from "@/components/cards/Sparkline";
import { compactNumber, longDate, shortDate } from "@/components/analytics/analyticsFormat";
import { getDeliveryStats, type DeliveryStats } from "@/services/deliveryStats";

type Load = { state: "loading" } | { state: "error" } | { state: "done"; stats: DeliveryStats };

/**
 * A published card's numbers (the stats view of its menu): views, likes,
 * replies and reposts now, a sparkline of the days Postory read them, since
 * when the history runs, and the way to the full /analytics page. Bluesky has
 * no views: its tile is left out and the line draws engagement instead.
 */
export function PostStatsPanel({
  scheduledPostId,
  connectionId,
  onBack,
}: {
  scheduledPostId: string;
  /** The delivery's account: where its auto-update switch and import live. */
  connectionId: string | null;
  onBack: () => void;
}) {
  const intl = useIntl();
  const [load, setLoad] = useState<Load>({ state: "loading" });

  useEffect(() => {
    let cancelled = false;
    getDeliveryStats(scheduledPostId)
      .then((stats) => {
        if (!cancelled) setLoad({ state: "done", stats });
      })
      .catch(() => {
        if (!cancelled) setLoad({ state: "error" });
      });
    return () => {
      cancelled = true;
    };
  }, [scheduledPostId]);

  const title = intl.formatMessage({ id: "calendar.post_stats.title", defaultMessage: "Stats" });

  return (
    <div data-testid="post-stats-panel" className="w-full space-y-3">
      <div className="flex items-center gap-1.5">
        <button
          type="button"
          onClick={onBack}
          aria-label={intl.formatMessage({ id: "calendar.card_menu.back", defaultMessage: "Back" })}
          className="tap-target grid size-6 place-items-center text-foreground-tertiary pointer-coarse:size-9 hover:text-foreground"
        >
          <ArrowLeft className="size-3.5" />
        </button>
        <p className="text-sm font-semibold text-foreground">{title}</p>
      </div>
      {load.state === "loading" && (
        <div className="flex justify-center py-4" role="status">
          <Loader2 className="size-4 animate-spin text-muted-foreground" />
        </div>
      )}
      {load.state === "error" && (
        <p className="text-xs text-block-text">
          {intl.formatMessage({ id: "calendar.post_stats.failed", defaultMessage: "Couldn't load the stats. Try again later." })}
        </p>
      )}
      {load.state === "done" && <StatsBody stats={load.stats} connectionId={connectionId} />}
      <Link
        // The delivery's own channel: /analytics auto-refreshes (1 credit) the one on screen.
        href={connectionId ? `/analytics?account=${encodeURIComponent(connectionId)}` : "/analytics"}
        className="tap-target inline-flex items-center gap-1 text-xs text-spot-text hover:underline"
        data-testid="post-stats-analytics-link"
      >
        <ChartLine className="size-3" aria-hidden />
        {intl.formatMessage({ id: "calendar.post_stats.open_analytics", defaultMessage: "Open analytics" })}
      </Link>
    </div>
  );
}

function StatsBody({ stats, connectionId }: { stats: DeliveryStats; connectionId: string | null }) {
  const intl = useIntl();
  const t = stats.totals;
  if (!stats.metricsAvailable || !t) {
    // Numbers come with the channel's next refresh, which the user starts on
    // its Data page (1 credit) — nothing refreshes on its own.
    if (connectionId) {
      return (
        <div className="space-y-2" data-testid="post-stats-empty">
          <p className="text-xs text-muted-foreground">
            {intl.formatMessage({
              id: "calendar.post_stats.refresh_to_read",
              defaultMessage: "No numbers yet. Refresh the channel's data to read them.",
            })}
          </p>
          <Link
            href={`/accounts/${encodeURIComponent(connectionId)}/data`}
            data-testid="post-stats-refresh-link"
            className="tap-target inline-flex items-center gap-1 text-xs text-spot-text hover:underline"
          >
            <RefreshCw className="size-3" aria-hidden />
            {intl.formatMessage({ id: "calendar.post_stats.open_data", defaultMessage: "Channel data" })}
          </Link>
        </div>
      );
    }
    return (
      <p className="text-xs text-muted-foreground" data-testid="post-stats-empty">
        {intl.formatMessage({
          id: "calendar.post_stats.none_yet",
          defaultMessage: "No numbers yet. They arrive with the channel's next refresh.",
        })}
      </p>
    );
  }
  const tiles: { key: string; label: string; value: number }[] = [];
  if (stats.viewsAvailable && t.views != null) {
    tiles.push({ key: "views", label: intl.formatMessage({ id: "calendar.post_stats.views", defaultMessage: "Views" }), value: t.views });
  }
  tiles.push(
    { key: "likes", label: intl.formatMessage({ id: "calendar.post_stats.likes", defaultMessage: "Likes" }), value: t.likes },
    { key: "replies", label: intl.formatMessage({ id: "calendar.post_stats.replies", defaultMessage: "Replies" }), value: t.replies },
    { key: "reposts", label: intl.formatMessage({ id: "calendar.post_stats.reposts", defaultMessage: "Reposts" }), value: t.reposts },
  );
  // Views where the network has them, else engagement: the line shows growth.
  const series = stats.daily.map((d) => (stats.viewsAvailable ? d.views : d.engagement) ?? 0);
  const first = stats.daily[0]?.date;
  const last = stats.daily[stats.daily.length - 1]?.date;

  return (
    <>
      {/* Each tile as wide as its words: "…" or "…" need more
          room than a quarter of the popover. */}
      <dl className="flex justify-between gap-3">
        {tiles.map((tile) => (
          <div key={tile.key} data-testid={`post-stats-${tile.key}`} className="min-w-0">
            <dt className="truncate text-[10.5px] text-foreground-tertiary">{tile.label}</dt>
            <dd className="truncate font-mono text-base font-medium tabular-nums text-foreground">{compactNumber(intl, tile.value)}</dd>
          </div>
        ))}
      </dl>
      {series.length >= 2 ? (
        <div>
          <Sparkline values={series} className="h-10 w-full" testId="post-stats-sparkline" />
          <div className="mt-0.5 flex justify-between text-[10.5px] text-foreground-tertiary">
            <span>{first ? shortDate(intl, first) : ""}</span>
            <span>{last ? shortDate(intl, last) : ""}</span>
          </div>
        </div>
      ) : null}
      {stats.historySince && (
        <p className="text-[11px] text-muted-foreground" data-testid="post-stats-history-since">
          {intl.formatMessage(
            { id: "calendar.post_stats.history_since", defaultMessage: "History since {date}" },
            { date: longDate(intl, stats.historySince) },
          )}
        </p>
      )}
    </>
  );
}
