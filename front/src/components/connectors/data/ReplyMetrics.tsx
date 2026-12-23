"use client";

import { Eye, Heart, MessageCircle, Repeat2, type LucideIcon } from "lucide-react";
import { useIntl, type IntlShape } from "react-intl";

import type { AccountDataReceivedReply } from "@/types/accountData";

import { compactPluralBasis, formatNumber } from "../connectorInsightsFormat";

export type ReplyMetricCounts = AccountDataReceivedReply["metrics"];

type MetricKind = "likes" | "replies" | "reposts" | "views";

/** The noun after a shown count ("1 like", "2 likes", "1.2K likes"), for a screen reader. */
function metricNoun(intl: IntlShape, kind: MetricKind, count: number): string {
  const n = compactPluralBasis(count);
  switch (kind) {
    case "likes":
      return intl.formatMessage({ id: "connectors.reply_metric.likes", defaultMessage: "{n, plural, one {like} other {likes}}" }, { n });
    case "replies":
      return intl.formatMessage({ id: "connectors.reply_metric.replies", defaultMessage: "{n, plural, one {reply} other {replies}}" }, { n });
    case "reposts":
      return intl.formatMessage({ id: "connectors.reply_metric.reposts", defaultMessage: "{n, plural, one {repost} other {reposts}}" }, { n });
    case "views":
      return intl.formatMessage({ id: "connectors.reply_metric.views", defaultMessage: "{n, plural, one {view} other {views}}" }, { n });
  }
}

/**
 * The counts above zero, in display order. A row of zeroes says nothing, so a
 * caller renders no metric row at all when this is empty. Quotes fold into
 * reposts, as X's own reply rows do.
 */
export function visibleMetrics(
  m: ReplyMetricCounts | null | undefined,
): { icon: LucideIcon; value: number; kind: MetricKind }[] {
  if (!m) return [];
  const all: { icon: LucideIcon; value: number; kind: MetricKind }[] = [
    { icon: Heart, value: m.likes ?? 0, kind: "likes" },
    { icon: MessageCircle, value: m.replies ?? 0, kind: "replies" },
    { icon: Repeat2, value: (m.reposts ?? 0) + (m.quotes ?? 0), kind: "reposts" },
    { icon: Eye, value: m.views ?? 0, kind: "views" },
  ];
  return all.filter((metric) => metric.value > 0);
}

/** The metric spans themselves — the caller owns the row around them. */
export function ReplyMetricItems({
  metrics,
}: {
  metrics: ReturnType<typeof visibleMetrics>;
}) {
  const intl = useIntl();
  return (
    <>
      {metrics.map(({ icon: Icon, value, kind }) => (
        <span key={kind} className="flex items-center gap-1 tabular-nums">
          <Icon className="size-3.5" aria-hidden />
          {formatNumber(value, intl.locale)}
          <span className="sr-only">{metricNoun(intl, kind, value)}</span>
        </span>
      ))}
    </>
  );
}
