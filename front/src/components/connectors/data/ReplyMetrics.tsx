"use client";

import { Eye, Heart, MessageCircle, Repeat2, type LucideIcon } from "lucide-react";
import { useIntl, type MessageDescriptor } from "react-intl";

import type { AccountDataReceivedReply } from "@/types/accountData";

import { formatNumber } from "../connectorInsightsFormat";

export type ReplyMetricCounts = AccountDataReceivedReply["metrics"];

const METRIC_LABEL = {
  likes: { id: "connectors.reply_metric.likes", defaultMessage: "likes" },
  replies: { id: "connectors.reply_metric.replies", defaultMessage: "replies" },
  reposts: { id: "connectors.reply_metric.reposts", defaultMessage: "reposts" },
  views: { id: "connectors.reply_metric.views", defaultMessage: "views" },
} satisfies Record<string, MessageDescriptor>;

/**
 * The counts above zero, in display order. A row of zeroes says nothing, so a
 * caller renders no metric row at all when this is empty. Quotes fold into
 * reposts, as X's own reply rows do.
 */
export function visibleMetrics(
  m: ReplyMetricCounts | null | undefined,
): { icon: LucideIcon; value: number; label: MessageDescriptor }[] {
  if (!m) return [];
  return [
    { icon: Heart, value: m.likes ?? 0, label: METRIC_LABEL.likes },
    { icon: MessageCircle, value: m.replies ?? 0, label: METRIC_LABEL.replies },
    { icon: Repeat2, value: (m.reposts ?? 0) + (m.quotes ?? 0), label: METRIC_LABEL.reposts },
    { icon: Eye, value: m.views ?? 0, label: METRIC_LABEL.views },
  ].filter((metric) => metric.value > 0);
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
      {metrics.map(({ icon: Icon, value, label }) => (
        <span key={label.id} className="flex items-center gap-1 tabular-nums">
          <Icon className="size-3.5" aria-hidden />
          {formatNumber(value, intl.locale)}
          <span className="sr-only">{intl.formatMessage(label)}</span>
        </span>
      ))}
    </>
  );
}
