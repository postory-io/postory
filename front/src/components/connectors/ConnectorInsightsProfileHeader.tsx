"use client";

import { Fragment } from "react";
import { useIntl } from "react-intl";
import { PlatformAvatar } from "@/components/ui/platform-avatar";
import { VerifiedBadge } from "@/components/ui/verified-badge";
import { accountLabel } from "@/lib/platformNames";
import { compactPluralBasis, formatNumber, profileCounts, repostsQuotesTitle } from "./connectorInsightsFormat";
import { ArrowUpRight } from "lucide-react";
import { cn } from "@/lib/utils";
import type {
  BlueskyProfileInsights,
  ChannelProfileInsights,
  ConnectorDetailResponse,
  ThreadsProfileInsights,
  XProfileInsights,
} from "@/types/connector";
import { Hint } from "@/components/ui/tooltip";

function Stat({ value, label }: { value: string; label: string }) {
  return (
    <div className="text-center">
      <p className="text-sm font-semibold">{value}</p>
      <p className="text-[12px] text-muted-foreground">{label}</p>
    </div>
  );
}

const TIKTOK_WEB_ORIGINS = ["https://www.tiktok.com/", "https://vm.tiktok.com/"];

/**
 * The TikTok profile's web page (user.info.profile): `profile_web_url` (TikTok's
 * `profile_web_link`), else `profile_url` (its `profile_deep_link`, a vm.tiktok.com
 * short link that opens the profile in a browser) — only a TikTok https address,
 * never an app scheme.
 */
export function tiktokProfileUrl(insights: ConnectorDetailResponse["profile_insights"]): string | null {
  if (!insights) return null;
  const links = insights as ChannelProfileInsights;
  return (
    [links.profile_web_url, links.profile_url].find(
      (url) => !!url && TIKTOK_WEB_ORIGINS.some((origin) => url.startsWith(origin)),
    ) ?? null
  );
}

/** Avatar, name, bio, follower counts and the last profile snapshot metrics. */
export function ConnectorInsightsProfileHeader({
  data,
}: {
  data: ConnectorDetailResponse;
}) {
  const intl = useIntl();
  const fmt = (n: number) => formatNumber(n, intl.locale);
  const label = {
    views: intl.formatMessage({ id: "connectors.profile.stat_views", defaultMessage: "Views" }),
    likes: intl.formatMessage({ id: "connectors.profile.stat_likes", defaultMessage: "Likes" }),
    replies: intl.formatMessage({ id: "connectors.profile.stat_replies", defaultMessage: "Replies" }),
    reposts: intl.formatMessage({ id: "connectors.profile.stat_reposts", defaultMessage: "Reposts" }),
    quotes: intl.formatMessage({ id: "connectors.profile.stat_quotes", defaultMessage: "Quotes" }),
    shares: intl.formatMessage({ id: "connectors.profile.stat_shares", defaultMessage: "Shares" }),
  };
  const insights = data.profile_insights;
  const isX = data.platform === "x";
  const isBluesky = data.platform === "bluesky";
  const hasSyncedProfile = isX || isBluesky || data.platform === "threads";
  const tiktokProfile = data.platform === "tiktok" ? tiktokProfileUrl(insights) : null;

  return (
    // A network with no synced-engagement block ends on its counts line: room above the divider.
    <div className={cn("space-y-3 px-5 pt-0", hasSyncedProfile ? "pb-0" : "pb-4")}>
      <div className="flex items-start justify-between gap-4">
        <div className="flex-1 min-w-0 [overflow-wrap:anywhere]">
          <h2 className="font-display text-2xl font-title tracking-[-0.035em]">
            {data.platform_display_name || data.platform_username}
            {/* inline-block: preflight makes svg display:block, which would drop it out of the line box when the name wraps */}
            <VerifiedBadge
              type={data.verified_type}
              className="size-5 inline-block align-text-bottom ml-1"
            />
          </h2>
          {data.platform_username && (
            <p className="ltr-run text-sm text-muted-foreground">
              {accountLabel(data)}
            </p>
          )}
          {data.bio && (
            <p className="text-sm whitespace-pre-wrap mt-6">{data.bio}</p>
          )}
          {tiktokProfile && (
            <a
              href={tiktokProfile}
              target="_blank"
              rel="noreferrer"
              data-testid="tiktok-profile-link"
              className={cn("tap-target flex w-fit items-center gap-1 text-sm underline underline-offset-2", data.bio ? "mt-2" : "mt-3")}
            >
              {intl.formatMessage({ id: "connectors.tiktok.open_profile", defaultMessage: "View TikTok profile" })}
              <ArrowUpRight aria-hidden className="size-3.5" />
            </a>
          )}
        </div>
        <PlatformAvatar
          platform={data.platform}
          avatarUrl={data.platform_avatar_url}
          username={data.platform_username}
          displayName={data.platform_display_name}
          size={84}
        />
      </div>

      {insights && (
        <p className="text-sm text-muted-foreground">
          {hasSyncedProfile && (
            <>
              {intl.formatMessage({
                id: "connectors.profile.profile_counts",
                defaultMessage: "Profile counts",
              })}
              {" · "}
            </>
          )}
          {data.platform === "tiktok" && "total_likes" in insights && typeof insights.total_likes === "number" && (
            <>
              {intl.formatMessage({ id: "connectors.tiktok.total_likes", defaultMessage: "{count} total likes" },
                { count: fmt(insights.total_likes) })}
              {profileCounts(data.platform, insights).length > 0 && " · "}
            </>
          )}
          {profileCounts(data.platform, insights).map(({ key, count }, index) => (
            <Fragment key={key}>
              {index > 0 && " · "}
              {key === "followers" && intl.formatMessage(
                { id: "connectors.profile.followers", defaultMessage: "{count} {n, plural, one {follower} other {followers}}" },
                { count: fmt(count), n: compactPluralBasis(count) },
              )}
              {key === "following" && intl.formatMessage(
                { id: "connectors.profile.following", defaultMessage: "{count} following" },
                { count: fmt(count) },
              )}
              {/* What a network read only by the channel refresh counts on its
                  profile (Instagram's posts): every fact read is shown. */}
              {key === "posts" && intl.formatMessage(
                { id: "connectors.profile.posts", defaultMessage: "{count} {n, plural, one {post} other {posts}}" },
                { count: fmt(count), n: compactPluralBasis(count) },
              )}
            </Fragment>
          ))}
        </p>
      )}

      {insights && hasSyncedProfile && (
        <div className="border-t pt-4">
          <p className="text-xs font-semibold">
            {intl.formatMessage({
              id: "connectors.profile.engagement_title",
              defaultMessage: "Synced post engagement",
            })}
          </p>
          <p className="mt-1 text-xs text-muted-foreground">
            {intl.formatMessage({
              id: "connectors.profile.engagement_explanation",
              defaultMessage:
                "Totals across your latest synced posts. Followers as of the last refresh.",
            })}
          </p>
        </div>
      )}
      {insights && isX && (
        <div className="grid grid-cols-3 gap-3 pt-2 pb-2 border-t sm:grid-cols-5">
          {(() => {
            const x = insights as XProfileInsights;
            return (
              <>
                <Stat value={fmt(x.views)} label={label.views} />
                <Stat value={fmt(x.likes)} label={label.likes} />
                <Stat
                  value={fmt(x.replies)}
                  label={label.replies}
                />
                <Stat value={fmt(x.reposts)} label={label.reposts} />
                <Stat value={fmt(x.quotes)} label={label.quotes} />
              </>
            );
          })()}
        </div>
      )}

      {/* Bluesky counts no views and has no shares: its four real counts. */}
      {insights && isBluesky && (
        <div
          data-testid="profile-metrics-bluesky"
          className="grid grid-cols-4 gap-3 pt-2 pb-2 border-t"
        >
          {(() => {
            const b = insights as BlueskyProfileInsights;
            return (
              <>
                <Stat value={fmt(b.likes)} label={label.likes} />
                <Stat value={fmt(b.replies)} label={label.replies} />
                <Stat value={fmt(b.reposts)} label={label.reposts} />
                <Stat value={fmt(b.quotes)} label={label.quotes} />
              </>
            );
          })()}
        </div>
      )}

      {/* Threads' totals from its synced posts; a network read only by the
          channel refresh (Instagram, Facebook) shows its follower count above,
          its posts' numbers on each post and in Analytics. */}
      {insights && data.platform === "threads" && (
        <div className="grid grid-cols-3 gap-3 pt-2 pb-2 border-t sm:grid-cols-5">
          {(() => {
            const t = insights as ThreadsProfileInsights;
            const repostsTotal = (t.reposts ?? 0) + (t.quotes ?? 0);
            return (
              <>
                <Stat value={fmt(t.views)} label={label.views} />
                <Stat value={fmt(t.likes)} label={label.likes} />
                <Stat
                  value={fmt(t.replies)}
                  label={label.replies}
                />
                <Hint content={t.quotes > 0 ? repostsQuotesTitle(intl, t.reposts, t.quotes) : null}>
                  <div className="text-center">
                    <p className="text-sm font-semibold">
                      {fmt(repostsTotal)}
                    </p>
                    <p className="text-[12px] text-muted-foreground">{label.reposts}</p>
                  </div>
                </Hint>
                <Stat value={fmt(t.shares ?? 0)} label={label.shares} />
              </>
            );
          })()}
        </div>
      )}
    </div>
  );
}
