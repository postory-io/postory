"use client";

import {
  Eye,
  EyeOff,
  Heart,
  MessageCircle,
  Play,
  Repeat2,
  ExternalLink,
  Send,
} from "lucide-react";
import Image from "next/image";
import { useMemo, useState } from "react";
import { useIntl } from "react-intl";
import { AccountAvatar } from "@/components/ui/account-avatar";
import { ViaAiAppChip } from "@/components/post/ViaAiAppChip";
import { isAgentWrite } from "@/lib/provenance";
import { cn } from "@/lib/utils";
import { ConnectorReplyParent } from "./ConnectorReplyParent";
import { BrokenMediaTile, MediaImage } from "./PostMediaFrame";
import { PostMediaLayout } from "@/components/post/media/PostMediaLayout";
import { MediaTile } from "@/components/post/media/MediaTile";
import { layoutMedia, placeholderRatio, presetFor } from "@/components/post/media/mediaLayout";
import { useMediaSizes } from "@/components/post/useMediaSizes";
import { formatNumber, openOnLabel, repostsQuotesTitle, timeAgo } from "./connectorInsightsFormat";
import type { ThreadsPost } from "@/types/connector";
import type { PostMedia as PostMediaFile } from "@/types/post";
import { Hint } from "@/components/ui/tooltip";

function isVideoType(mediaType: string | undefined): boolean {
  return mediaType === "VIDEO";
}

function isImageType(mediaType: string | undefined): boolean {
  return (
    mediaType === "IMAGE" ||
    mediaType === "CAROUSEL_ALBUM" ||
    mediaType === "CAROUSEL"
  );
}

export function PostMedia({ post, platform }: { post: ThreadsPost; platform?: string | null }) {
  const intl = useIntl();
  const mediaAlt = intl.formatMessage({ id: "connectors.post.media_alt", defaultMessage: "Post media" });
  // X uses media_urls (list); Threads uses media_url (single). Fall back across both.
  const urls =
    post.media_urls && post.media_urls.length > 0
      ? post.media_urls
      : post.media_url
        ? [post.media_url]
        : [];

  if (urls.length === 0 && !post.video_urls?.length) return null;

  if (isVideoType(post.media_type)) {
    // X stores the THUMBNAIL in media_urls and the playable mp4 in video_urls.
    // Feeding the thumbnail to `src` is why X videos rendered a dead frame.
    // Threads has no video_urls, so it keeps the `#t=0.001` trick — that hack
    // exists only to make a browser paint the first frame as a stand-in poster,
    // and a real poster is strictly better where we have one.
    const mp4 = post.video_urls?.[0];
    // A network that gives the cover alone (TikTok, a Facebook video whose file it
    // keeps): the cover under a play mark, opening the post there. Never an image
    // in a player: that is a dead black box.
    if (!mp4 && post.media_urls?.[0]) {
      return <VideoCover key={post.media_urls[0]} src={post.media_urls[0]} href={post.permalink ?? undefined} alt={post.text || mediaAlt} />;
    }
    return <ImportedVideo src={mp4 ?? urls[0]} poster={mp4 ? urls[0] : undefined} platform={platform} alt={mediaAlt} />;
  }

  if (!isImageType(post.media_type) || urls.length === 0) return null;

  return <ImportedPhotos urls={urls} platform={platform} alt={post.text?.slice(0, 100) || mediaAlt} />;
}

/** A video's cover under a play mark, opening the post on its network; a cover that will not load is the plain unavailable tile. */
function VideoCover({ src, href, alt }: { src: string; href?: string; alt: string }) {
  const [broken, setBroken] = useState(false);
  return (
    <a href={href} target="_blank" rel="noopener noreferrer" className={cn("relative mt-2 block", !broken && "w-fit")}>
      {broken ? (
        <BrokenMediaTile className="aspect-video w-full" />
      ) : (
        <>
          <Image src={src} alt={alt} width={450} height={600} onError={() => setBroken(true)}
            className="max-h-[500px] w-auto rounded-lg object-contain" />
          <span aria-hidden className="pointer-events-none absolute inset-0 grid place-items-center">
            <span className="grid size-14 place-items-center rounded-full bg-black/55">
              <Play className="ml-0.5 size-7 fill-white text-white" />
            </span>
          </span>
        </>
      )}
    </a>
  );
}

/** A network's file as a tile draws it (it has no row of ours). */
function importedFile(url: string, mediaType: "image" | "video", alt: string): PostMediaFile {
  return {
    id: url, publicUrl: url, mediaType, mimeType: mediaType === "video" ? "video/mp4" : "image/jpeg", fileSize: 0,
    fileName: "", status: "uploaded", position: 0, uploadedAt: null, expiresAt: null, altText: alt,
  };
}

/**
 * An imported post's video as every post's lone video shows (MediaTile's
 * player): its first frame under a play mark at its own shape in its
 * network's layout, playing in place, the browser's controls only once it
 * plays. A file that will not load shows its poster in the same box where it has one.
 */
function ImportedVideo({ src, poster, platform, alt }: { src: string; poster?: string; platform?: string | null; alt: string }) {
  const [broken, setBroken] = useState(false);
  const video = useMemo(() => importedFile(src, "video", alt), [src, alt]);
  const still = useMemo(() => (poster ? importedFile(poster, "image", alt) : null), [poster, alt]);
  // The box takes the poster's shape where there is one (an HLS playlist has no size to read), else the video's.
  const sized = still ?? video;
  const size = useMediaSizes([sized])(sized);
  const preset = presetFor(platform);
  const layout = layoutMedia(preset, [size ? size.width / size.height : placeholderRatio("video")]);
  if (!layout) return null;
  return (
    <PostMediaLayout
      className="mt-2"
      layout={layout}
      count={1}
      radius={preset.radius}
      gap={preset.gap}
      renderTile={() =>
        broken && still ? (
          // The file will not play here (Bluesky's HLS in a browser without it): its poster, in the same box.
          <MediaTile key="poster" item={still} fit="contain" badges={false} className="size-full" />
        ) : (
          <MediaTile key="video" item={video} poster={poster} fit="contain" player className="size-full" onError={() => setBroken(true)} />
        )
      }
    />
  );
}

/**
 * An imported post's photos as its network lays them out (`mediaLayout`, its
 * platform's preset): one at its own shape, several as the feed's grid or
 * strip. The CDN's sizes come in as each photo loads (none are stored).
 */
function ImportedPhotos({ urls, platform, alt }: { urls: string[]; platform?: string | null; alt: string }) {
  const [ratios, setRatios] = useState<Record<number, number>>({});
  const preset = presetFor(platform);
  const layout = layoutMedia(preset, urls.map((_, i) => ratios[i] ?? 1));
  if (!layout) return null;
  return (
    <PostMediaLayout
      className="mt-2"
      layout={layout}
      count={urls.length}
      radius={preset.radius}
      gap={preset.gap}
      keyOf={(i) => `${i}-${urls[i]}`}
      renderTile={(i) => (
        <div className="relative size-full bg-muted">
          <MediaImage
            src={urls[i]}
            alt={urls.length > 1 ? `${alt.slice(0, 80)} ${i + 1}` : alt}
            fill
            className="object-cover"
            sizes={urls.length > 1 ? "(max-width: 768px) 50vw, 300px" : "(max-width: 768px) 100vw, 600px"}
            fallbackClassName="absolute inset-0 rounded-none"
            onLoad={(e) => {
              const img = e.currentTarget;
              if (img.naturalWidth && img.naturalHeight) {
                const ratio = img.naturalWidth / img.naturalHeight;
                setRatios((prev) => (prev[i] === ratio ? prev : { ...prev, [i]: ratio }));
              }
            }}
          />
        </div>
      )}
    />
  );
}

export function PostItem({
  post,
  avatarUrl,
  username,
  platform,
  compact = false,
}: {
  post: ThreadsPost;
  avatarUrl: string | null;
  username: string | null;
  /** The channel's network: what its "Open on …" link names. */
  platform: string | null;
  compact?: boolean;
}) {
  // For a repost, render the ORIGINAL author (avatar + handle) and a small
  // "reposted" label naming the connection owner — so it reads as a repost,
  // not the user's own post.
  const intl = useIntl();
  const isRepost = !!post.is_repost;
  const displayName = isRepost
    ? post.author_display_name ||
      post.author_username ||
      intl.formatMessage({ id: "connectors.post.unknown_author", defaultMessage: "Unknown" })
    : username;
  const openOn = openOnLabel(intl, platform);
  const displayAvatar = isRepost ? post.author_avatar_url ?? null : avatarUrl;
  return (
    <div className={compact ? "py-2 px-5" : "py-4 px-5"}>
      {isRepost && (
        <div className="mb-1.5 flex items-center gap-1.5 text-xs text-muted-foreground">
          <Repeat2 className="size-3.5" />
          <span className="truncate">
            {username
              ? intl.formatMessage(
                  { id: "connectors.post.handle_reposted", defaultMessage: "@{handle} reposted" },
                  { handle: username },
                )
              : intl.formatMessage({ id: "connectors.post.user_reposted", defaultMessage: "User reposted" })}
          </span>
        </div>
      )}
      <div className="flex gap-3">
        <div className="shrink-0 pt-0.5">
          <AccountAvatar
            avatarUrl={displayAvatar}
            username={isRepost ? post.author_username : username}
            displayName={displayName}
            size={compact ? 28 : 36}
          />
        </div>

        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2">
            <span className="text-sm font-semibold truncate">{displayName}</span>
            {isRepost && post.author_username && (
              <span className="ltr-run text-xs text-muted-foreground shrink-0">
                @{post.author_username}
              </span>
            )}
            {post.timestamp && (
              <span className="text-xs text-muted-foreground shrink-0">
                {timeAgo(post.timestamp, intl)}
              </span>
            )}
            {/* A self-thread part is the user's own writing, so it stays in the
                feed — the label only stops it reading as a stray one-liner. */}
            {post.is_self_thread && (
              <span className="shrink-0 rounded-xl border border-line2 px-1.5 py-px text-[10.5px] text-faint">
                {intl.formatMessage({ id: "connectors.post.thread_tag", defaultMessage: "thread" })}
              </span>
            )}
            {/* Provenance, not a status: this post was sent through a
                connected AI app rather than composed in Postory. Renders
                nothing for every other writer.

                The wrapper keeps the chip out of the row's flex shrink: it and
                the name were the only shrinkable items, so a narrow row split
                the overflow between them and clipped "via Claude Code" down to
                "via Claude" — the one word that carries the meaning. The name
                truncates for a living and yields instead. The `isAgentWrite` test is
                the chip's own (it renders null for anything else); repeating it here
                keeps an empty wrapper — and the row gap it would still take —
                out of every other row. */}
            {isAgentWrite(post.created_via) && (
              <span className="flex shrink-0">
                <ViaAiAppChip
                  createdVia={post.created_via}
                  clientKind={post.mcp_client_kind}
                  clientLabel={post.mcp_client_label}
                />
              </span>
            )}
            {post.permalink && (
              <Hint content={openOn}>
                <a
                  href={post.permalink}
                  target="_blank"
                  rel="noopener noreferrer"
                  aria-label={openOn}
                  // A bare 14px glyph is unhittable with a thumb; the negative
                  // margin keeps the row's own box unchanged while the padding
                  // grows the hit area to ~34px on a phone.
                  className="ml-auto shrink-0 text-muted-foreground transition-colors hover:text-foreground max-sm:-m-2.5 max-sm:p-2.5 sm:pointer-coarse:-m-3.5 sm:pointer-coarse:p-3.5"
                >
                  <ExternalLink className="size-3.5" />
                </a>
              </Hint>
            )}
          </div>

          {post.text && (
            <p className="text-sm whitespace-pre-wrap break-words mt-1">
              {post.text}
            </p>
          )}

          <PostMedia post={post} platform={platform} />

          <PostMetrics post={post} platform={platform} />
        </div>
      </div>
    </div>
  );
}

function PostDate({ timestamp }: { timestamp?: string }) {
  const intl = useIntl();
  if (!timestamp) return null;
  return (
    <span className="text-muted-foreground/70 ml-1">
      ·{" "}
      {intl.formatDate(timestamp, { month: "short", day: "numeric", year: "numeric" })}{" "}
      {intl.formatTime(timestamp, { hour: "2-digit", minute: "2-digit" })}
    </span>
  );
}

/**
 * The counts row. What a platform cannot count is said, never drawn as a 0
 * (`x_data/platform_metrics.py`): a Threads post before 2024-04-13 has no
 * counts at all, and Bluesky has no view counts. Nor is one never read yet: a
 * post Postory just published waits for the channel's next refresh.
 */
export function PostMetrics({ post, platform }: { post: ThreadsPost; platform?: string | null }) {
  const intl = useIntl();
  const fmt = (n: number) => formatNumber(n, intl.locale);
  if (post.provisional) {
    return (
      <div
        data-testid="post-metrics-unread"
        className="flex flex-wrap items-center gap-x-5 gap-y-1 mt-3 text-xs text-muted-foreground"
      >
        <span>{intl.formatMessage({ id: "connectors.post.counts_unread", defaultMessage: "No numbers yet" })}</span>
        <span className="ml-auto">
          <PostDate timestamp={post.timestamp} />
        </span>
      </div>
    );
  }
  if (post.metrics_available === false) {
    return (
      <div
        data-testid="post-metrics-unavailable"
        className="flex flex-wrap items-center gap-x-5 gap-y-1 mt-3 text-xs text-muted-foreground"
      >
        <Hint
          content={platform === "threads" ? intl.formatMessage({
            id: "connectors.post.counts_before_threads_api",
            defaultMessage: "Threads gives no counts for posts before Apr 13, 2024",
          }) : null}
        >
          <span>
            {intl.formatMessage({ id: "connectors.post.counts_unavailable", defaultMessage: "Counts unavailable for this post" })}
          </span>
        </Hint>
        <span className="ml-auto">
          <PostDate timestamp={post.timestamp} />
        </span>
      </div>
    );
  }
  if (platform === "tiktok") {
    const metrics = [
      [Eye, post.views, intl.formatMessage({ id: "connectors.rules.views", defaultMessage: "Views" })],
      [Heart, post.likes, intl.formatMessage({ id: "connectors.rules.likes", defaultMessage: "Likes" })],
      [MessageCircle, post.replies, intl.formatMessage({ id: "connectors.rules.comments", defaultMessage: "Comments" })],
      [Send, post.reposts, intl.formatMessage({ id: "connectors.rules.shares", defaultMessage: "Shares" })],
    ] as const;
    return <div className="mt-3 flex flex-wrap gap-x-5 gap-y-1 text-xs text-muted-foreground">
      {metrics.map(([Icon, count, label]) => <Hint key={label} content={label}><span className="inline-flex items-center gap-1">
        <Icon aria-hidden className="size-4" /><span className="sr-only">{label} </span>{typeof count === "number" ? fmt(count) : "—"}
      </span></Hint>)}
      <span className="ml-auto"><PostDate timestamp={post.timestamp} /></span>
    </div>;
  }
  const noViews = post.views_available === false;
  return (
    <div className="flex flex-wrap items-center gap-x-5 gap-y-1 mt-3 text-muted-foreground">
      <span className="flex items-center gap-1.5 text-xs">
        <Heart className="size-4" />
        {post.likes > 0 && fmt(post.likes)}
      </span>
      <span className="flex items-center gap-1.5 text-xs">
        <MessageCircle className="size-4" />
        {post.replies > 0 && fmt(post.replies)}
      </span>
      <Hint content={(post.quotes ?? 0) > 0 ? repostsQuotesTitle(intl, post.reposts, post.quotes ?? 0) : null}>
        <span className="flex items-center gap-1.5 text-xs">
          <Repeat2 className="size-4" />
          {post.reposts + (post.quotes ?? 0) > 0 &&
            fmt(post.reposts + (post.quotes ?? 0))}
        </span>
      </Hint>
      {(post.shares ?? 0) > 0 && (
        <span className="flex items-center gap-1.5 text-xs">
          <Send className="size-4" />
          {fmt(post.shares ?? 0)}
        </span>
      )}
      <span className="flex items-center gap-1.5 text-xs ml-auto">
        {noViews ? (
          <Hint content={intl.formatMessage({ id: "connectors.post.bluesky_no_views", defaultMessage: "Bluesky has no view counts" })}>
            <span data-testid="post-views-unavailable" className="flex items-center gap-1.5">
              <EyeOff className="size-4" aria-hidden />
              <span>{intl.formatMessage({ id: "connectors.post.no_views", defaultMessage: "no views" })}</span>
            </span>
          </Hint>
        ) : (
          <>
            <Eye className="size-4" />
            {fmt(post.views)}
          </>
        )}
        <PostDate timestamp={post.timestamp} />
      </span>
    </div>
  );
}

export function ReplyItem({
  reply,
  avatarUrl,
  username,
  platform,
}: {
  reply: ThreadsPost;
  avatarUrl: string | null;
  username: string | null;
  platform: string;
}) {
  const parent = reply.parent;

  return (
    <div className="py-4 px-5">
      {parent && (
        <ConnectorReplyParent
          parent={parent}
          platform={platform}
          inReplyToId={reply.in_reply_to_id}
        />
      )}
      <PostItem post={reply} avatarUrl={avatarUrl} username={username} platform={platform} />
    </div>
  );
}

/** Placeholder rows while a stream's first page is in flight. */
export function PostSkeletonRows({ rows = 4 }: { rows?: number }) {
  return (
    <div className="divide-y divide-border" data-testid="feed-skeleton">
      {Array.from({ length: rows }).map((_, i) => (
        <div key={i} className="flex gap-3 py-4 px-5">
          <div className="size-9 shrink-0 animate-pulse rounded-full bg-muted" />
          <div className="flex-1 space-y-2">
            <div className="h-3 w-32 animate-pulse rounded bg-muted" />
            <div className="h-3 w-full animate-pulse rounded bg-muted" />
            <div className="h-3 w-4/5 animate-pulse rounded bg-muted" />
            <div className="h-3 w-24 animate-pulse rounded bg-muted/70" />
          </div>
        </div>
      ))}
    </div>
  );
}
