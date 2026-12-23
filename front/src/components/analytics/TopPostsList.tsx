"use client";

import { ArrowUpRight } from "lucide-react";
import { useIntl } from "react-intl";

import { StatCard } from "@/components/cards/StatCard";
import { FAINT, FOCUS, HAIRLINES, HOVER_WELL } from "@/components/cards/cardStyles";
import { PUBLIC_ONLY_TEXT } from "@/components/connectors/data/publicOnlyText";
import { compactPluralBasis } from "@/components/connectors/connectorInsightsFormat";
import { cn } from "@/lib/utils";
import type { AnalyticsOverview, AnalyticsTopPost } from "@/services/analytics";

import { compactNumber, postDate } from "./analyticsFormat";

function PostRow({ post, rank, views, tz }: { post: AnalyticsTopPost; rank: number; views: boolean; tz: string }) {
  const intl = useIntl();
  const text = post.text_truncated ? `${post.text}…` : post.text;
  const body = (
    <>
      <span className="w-5 shrink-0 pt-0.5 font-mono text-[11px] tabular-nums text-faint">{rank}</span>
      <span className="min-w-0 flex-1">
        <span className="line-clamp-2 text-[13.5px] leading-snug text-foreground [overflow-wrap:anywhere]">
          {text ||
            intl.formatMessage({ id: "analytics.top.no_text", defaultMessage: "Post without text" })}
        </span>
        <span className="mt-1 flex flex-wrap gap-x-3 text-[12px] tabular-nums text-muted-foreground">
          {post.posted_at && <span>{postDate(intl, post.posted_at, tz)}</span>}
          {views && post.views != null && (
            <span>
              {intl.formatMessage(
                { id: "analytics.top.views", defaultMessage: "{count} {n, plural, one {view} other {views}}" },
                { count: compactNumber(intl, post.views), n: compactPluralBasis(post.views) },
              )}
            </span>
          )}
          <span>
            {intl.formatMessage(
              { id: "analytics.top.engagements", defaultMessage: "{count} {n, plural, one {engagement} other {engagements}}" },
              { count: compactNumber(intl, post.engagement), n: compactPluralBasis(post.engagement) },
            )}
          </span>
        </span>
      </span>
      {post.url && <ArrowUpRight aria-hidden className="mt-0.5 size-4 shrink-0 text-faint" />}
    </>
  );
  const row = "flex min-w-0 items-start gap-3 px-3 py-3";
  return (
    <li data-testid="analytics-top-post">
      {post.url ? (
        <a
          href={post.url}
          target="_blank"
          rel="noopener noreferrer"
          className={cn(row, HOVER_WELL, FOCUS)}
          aria-label={intl.formatMessage(
            { id: "analytics.top.open", defaultMessage: "Open post {rank} on the platform" },
            { rank },
          )}
        >
          {body}
        </a>
      ) : (
        <div className={row}>{body}</div>
      )}
    </li>
  );
}

/** The period's posts with the most engagement (`performance.summarize`'s top three). */
export function TopPostsList({ overview, publicOnly = false }: { overview: AnalyticsOverview; publicOnly?: boolean }) {
  const intl = useIntl();
  const posts = overview.top_posts;
  return (
    <StatCard
      title={intl.formatMessage({ id: "analytics.top.title", defaultMessage: "Top posts" })}
      tightHeader
      data-testid="analytics-top-posts"
    >
      {posts.length === 0 ? (
        <p className={cn("px-5 pb-5 text-[13px]", FAINT)}>
          {publicOnly
            ? `${intl.formatMessage(PUBLIC_ONLY_TEXT.title)} ${intl.formatMessage(PUBLIC_ONLY_TEXT.hint)}`
            : intl.formatMessage({ id: "analytics.top.none", defaultMessage: "No posts with counts in this period yet." })}
        </p>
      ) : (
        <ul className={cn("px-2 pb-2", HAIRLINES)}>
          {posts.map((post, i) => (
            <PostRow key={post.id} post={post} rank={i + 1} views={overview.views_available} tz={overview.period.tz} />
          ))}
        </ul>
      )}
    </StatCard>
  );
}
