"use client";
import { useEffect, useLayoutEffect, useRef, useState, type MouseEvent, type RefObject } from "react";
import { ArrowLeft, CalendarClock, CalendarX2, CircleStop, Copy, Pencil, RefreshCw, Send, Trash2 } from "lucide-react";
import { useIntl } from "react-intl";
import { scheduledFailureMessage, stoppedPartwayMessage } from "@/components/post/publishFailureMessage";
import { stopWaitingLabel } from "@/components/post/StopWaitingDialog";
import { MediaGallery } from "@/components/post/MediaGallery";
import { postTypeLabel } from "@/components/post/postTypeIssues";
import { ThreadPreview, type ThreadPreviewPart } from "@/components/post/ThreadPreview";
import { CardMediaCap } from "@/components/post/network-card/mediaCap";
import { NetworkPostCard } from "@/components/post/network-card/NetworkPostCard";
import { accountAuthor, oneAccountNetwork } from "@/components/post/network-card/oneAccount";
import { SharePreviewButton } from "@/components/share/SharePreviewButton";
import { PlatformAvatar } from "@/components/ui/platform-avatar";
import { NextPartWhen } from "@/components/post/NextPartWhen";
import { partsOutLabel } from "@/lib/nextPart";
import { useNetworks } from "@/contexts/NetworksContext";
import { approvedMedia } from "@/lib/approvedDelivery";
import { rowsOf } from "@/lib/calendarGroups";
import { postTypeFor } from "@/lib/networkLimits";
import { atHandle } from "@/lib/platformNames";
import { cn } from "@/lib/utils";
import { getPost } from "@/services/posts";
import { getScheduledPost } from "@/services/scheduled-posts";
import type { WaitingDelivery } from "@/services/platformDeletions";
import type { CalendarMedia, CalendarPostItem } from "@/types/calendar";
import type { Post, PostMedia } from "@/types/post";
import type { ScheduledPost } from "@/types/scheduled-post";
import { CardSourceHeader } from "../cards/CardSource";
import { CardStatusIcon } from "../cards/CardStatusIcon";
import { cardStatusKind, cardStatusTitle, cardStatusWord } from "../cards/cardStatus";
import { CardPostLinks } from "../cards/CardMenuParts";
import { CardStatusBadge } from "../cards/CardStatusBadge";
import { isOverdue } from "../cards/usePostCardState";
import { useWaitingRows } from "../cards/useWaitingRows";
import { formatClock } from "../timeFormat";
import { useClientNow } from "@/hooks/useClientNow";

function partsOf(post: Post): ThreadPreviewPart[] {
  return [
    { content: post.content, media: post.media },
    ...post.segments.map((s) => ({ content: s.content, media: s.media, delaySeconds: s.delaySeconds })),
  ];
}

/**
 * What one delivery sends: the copy the user approved in an AI app when the
 * row is frozen on it, else this account's own copy (its variant) — never the
 * parent post's, which another account's override or a later edit changed.
 */
export function deliveryPartsOf(row: ScheduledPost): ThreadPreviewPart[] {
  const approved = approvedMedia(row);
  if (approved && row.approvedDelivery) {
    return row.approvedDelivery.parts.map((part, i) => ({ content: part.content, media: approved[i] }));
  }
  if (row.postSegments.length > 0) return row.postSegments.map((seg) => ({ content: seg.content, media: seg.media }));
  return [{ content: row.postContent ?? row.postParts[0] ?? "", media: row.postMedia }];
}

/**
 * What the peek shows until (or instead of) the full read: the card's own
 * excerpt and the media its card draws — never an empty media list for a post
 * that has media (a media-first preview would read it as "no photo yet").
 */
export function cardPartsOf(item: CalendarPostItem): ThreadPreviewPart[] {
  const source: CalendarMedia[] = item.media ?? (item.previewMedia ? [item.previewMedia] : []);
  const media = source.map((m, i): PostMedia => ({
    id: `card-${i}`,
    publicUrl: m.url,
    mediaType: m.mediaType,
    mimeType: m.mediaType === "video" ? "video/mp4" : m.mediaType === "audio" ? "audio/mpeg" : m.gif ? "image/gif" : "image/jpeg",
    fileSize: 0,
    fileName: m.name ?? "",
    ...(m.durationSeconds ? { durationSeconds: m.durationSeconds } : {}),
    status: "uploaded",
    position: i,
    uploadedAt: null,
    expiresAt: null,
    ...(m.width && m.height ? { width: m.width, height: m.height } : {}),
  }));
  return [{ content: item.contentPreview, media }];
}

/**
 * The popover is as wide as its action row on one line (`w-max`, from 22rem to
 * the viewport): every other block fills that width and adds none of its own,
 * so a long line of the post never widens it.
 */
const FILL = "w-0 min-w-full";

// A Month row's only menu: 32px to a mouse, 44px to a finger.
const action =
  "inline-flex h-8 pointer-coarse:h-11 items-center gap-1.5 rounded-lg border border-line2 bg-background px-2 text-[12px] text-foreground hover:border-foreground disabled:pointer-events-none disabled:opacity-50 [&_svg]:size-3.5";

/** A frame never shrinks below this (text drawn over it stays legible): past it the peek scrolls. */
const FRAME_FLOOR = 200;
const OVERLAID_FRAME_FLOOR = 300;
/** A frame's height until the peek is measured. */
const FRAME_DEFAULT = 320;

/**
 * A feed post's frame (TikTok's 9:16, an Instagram photo) as tall as the peek
 * has room for: the whole post and its first account row sit above the
 * sticky actions at the popover's full height, never under them. Measured,
 * since the room left depends on the notice, the caption and how the actions
 * wrap; null until measured (the frame at its own size).
 */
function useFrameFit(root: RefObject<HTMLDivElement | null>, active: boolean, floor: number): number | null {
  const [height, setHeight] = useState<number | null>(null);
  useLayoutEffect(() => {
    const peek = root.current;
    const scroller = peek?.parentElement;
    if (!active || !peek || !scroller) return;
    const fit = () => {
      const frame = peek.querySelector<HTMLElement>("[data-testid=post-peek-body] img, [data-testid=post-peek-body] video");
      const bar = peek.querySelector<HTMLElement>("[data-testid=post-peek-actions]");
      const room = parseFloat(getComputedStyle(scroller).maxHeight);
      if (!frame || !bar || !Number.isFinite(room)) return;
      // What must show: the first account row (with its divider and the gap above the actions), else the post.
      const end = peek.querySelector<HTMLElement>("[data-testid=post-peek-accounts] li") ?? peek.querySelector<HTMLElement>("[data-testid=post-peek-body]");
      if (!end) return;
      const top = scroller.getBoundingClientRect().top - scroller.scrollTop;
      const needed = end.getBoundingClientRect().bottom - top + 13 + bar.offsetHeight;
      const next = Math.max(floor, Math.floor(frame.getBoundingClientRect().height + room - needed));
      setHeight((prev) => (prev !== null && Math.abs(prev - next) < 2 ? prev : next));
    };
    fit();
    const watch = new ResizeObserver(fit);
    watch.observe(peek);
    watch.observe(scroller);
    return () => watch.disconnect();
  }, [root, active, floor]);
  return active ? height : null;
}

/**
 * A card's peek: the post as it goes out — the account, the full text, the
 * media and every thread part — with each account's status and why one
 * failed, and the card's actions one click away. Read-only: "Open" is the
 * composer.
 */
export function PostPeek({
  item,
  onOpen,
  onPublishNow,
  onReschedule,
  retry,
  onStop,
  onDuplicate,
  duplicateBusy,
  del,
}: {
  item: CalendarPostItem;
  onOpen: () => void;
  /** The card's Publish now… (`useCardPublishNow`); absent when nothing of it can go out now. */
  onPublishNow?: () => void;
  /** Absent when the card cannot move (published, a draft goes to the composer). */
  onReschedule?: () => void;
  /** A failed Publish now's Retry of the deliveries that failed; absent on every other card. */
  retry?: { busy: boolean; start: () => void } | null;
  /** Stop what still waits of a card going out now (its confirm is the card's). */
  onStop?: (delivery: WaitingDelivery) => void;
  onDuplicate: () => void;
  duplicateBusy: boolean;
  del: {
    kind: string | null;
    cancels?: boolean;
    label: string;
    busy: boolean;
    start: (e: MouseEvent) => void;
    /** An archived card's Back to Draft. */
    restore?: { label: string; start: (e: MouseEvent) => void } | null;
  };
}) {
  const intl = useIntl();
  const now = useClientNow();
  // The catalog picks the preview (and names a Page bare): re-render when it lands.
  useNetworks();
  // A draft or an archived post: no delivery, the post itself is read.
  const unscheduled = !!item.postStatus;
  const archived = item.postStatus === "archived";
  // A "Publish now" delivery: no read gives its own parts by id, and the post
  // may have been edited since it went out — the card's excerpt of what was
  // sent, said to be one, never the parent's current copy.
  // A failed one sent nothing, one still going out is not done: they read the post, as a draft does.
  const direct = !unscheduled && item.delivery === "direct" && item.status !== "failed" && item.status !== "publishing";
  // A scheduled card reads its own delivery (the account's copy, or the one
  // approved in an AI app); a draft, an archived post or a failed Publish now, the post.
  const deliveryId = unscheduled || item.delivery === "direct" ? null : item.id;
  const [full, setFull] = useState<ThreadPreviewPart[] | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (direct) return;
    let live = true;
    const read = deliveryId ? getScheduledPost(deliveryId).then(deliveryPartsOf) : getPost(item.postId).then(partsOf);
    read.then((p) => live && setFull(p)).catch(() => live && setFailed(true));
    return () => {
      live = false;
    };
  }, [item.postId, deliveryId, direct]);

  const rows = unscheduled ? [] : rowsOf(item);
  const stopRows = useWaitingRows(item, !!onStop);
  const at = new Date(item.publishedAt ?? item.scheduledAt);
  const when = `${intl.formatDate(at, { weekday: "short", month: "short", day: "numeric" })} · ${formatClock(item.startTime, intl.locale)}`;
  const parts: ThreadPreviewPart[] = full ?? cardPartsOf(item);
  const platform = item.socialConnectionPlatform;
  // One account: the post drawn by its network's own card, the one the composer
  // previewed and the share link shows; several accounts or none keep our own card.
  const network = oneAccountNetwork(unscheduled ? (platform ? 1 : 0) : rows.length, platform);
  const postType = network ? postTypeFor(network, item.postType) : null;
  // One network: its feed's media layout; a group over several: the default.
  const mediaPlatform = new Set(rows.map((r) => r.socialConnectionPlatform)).size > 1 ? null : platform;
  const statusKind = cardStatusKind(item, unscheduled, isOverdue(item, now));
  const peekRef = useRef<HTMLDivElement>(null);
  // Text over the frame (TikTok's and Snapchat's overlay, a story's account) stays legible.
  const overlaid = network === "tiktok" || network === "snapchat" || (postType?.frame === "vertical" && postType.caption === false);
  const frameMaxHeight = useFrameFit(peekRef, !!network, overlaid ? OVERLAID_FRAME_FLOOR : FRAME_FLOOR);

  return (
    <div ref={peekRef} data-testid="post-peek" className="flex flex-col gap-3">
      {/* The card's source and labels, then the day and time and the status, its word spelled out. */}
      <div data-testid="post-peek-head" className={cn(FILL, "flex flex-wrap items-center gap-x-2 gap-y-1")}>
        <CardSourceHeader item={item} className="min-w-0 rounded-md" />
        <span className="ml-auto inline-flex shrink-0 items-center gap-1.5 text-[12px]">
          <span className="font-mono tabular-nums text-dim">{when}</span>
          <CardStatusIcon kind={statusKind} failureCode={item.failureCode} title={cardStatusTitle(statusKind, item, intl)} />
          <span data-testid="post-peek-status" className="font-medium text-foreground">
            {statusKind === "publishing" && item.nextPart
              ? partsOutLabel(item.nextPart, intl)
              : cardStatusWord(statusKind, intl, item.failureCode)}
          </span>
        </span>
      </div>
      <div
        className={cn(FILL, !full && !failed && !direct && "animate-pulse")}
        data-testid="post-peek-body"
        data-loaded={!!full}
      >
        {direct && (
          <p data-testid="post-peek-partial" className="mb-2 text-[11.5px] text-dim">
            {intl.formatMessage({ id: "calendar.peek.published_excerpt", defaultMessage: "Preview of the published text" })}
          </p>
        )}
        {failed && (
          // The text below is the card's short preview: say so, never pass it off as the whole post.
          <p data-testid="post-peek-load-failed" role="status" className="mb-2 text-[11.5px] text-block-text">
            {intl.formatMessage({ id: "calendar.peek.load_failed", defaultMessage: "Couldn't load full preview" })}
          </p>
        )}
        {network ? (
          // The frame narrows to the peek's room; the caption and later parts fill its width.
          <CardMediaCap maxHeight={frameMaxHeight ?? (overlaid ? 400 : FRAME_DEFAULT)}>
            <NetworkPostCard
              hideEngagement
              post={{
                platform: network,
                author: accountAuthor({
                  platform_username: item.socialConnectionUsername,
                  platform_display_name: item.socialConnectionDisplayName,
                  platform_avatar_url: item.socialConnectionAvatarUrl,
                }),
                parts,
                postType,
                postTypeLabel: postType ? postTypeLabel(intl, network, postType) : null,
                // No counts of our own making; the day and time are in the head above.
                stats: null,
                time: null,
              }}
            />
          </CardMediaCap>
        ) : parts.length > 1 ? (
          <ThreadPreview
            parts={parts}
            platform={item.socialConnectionPlatform}
            userName={item.socialConnectionUsername}
            userAvatarUrl={item.socialConnectionAvatarUrl}
            alwaysExpanded
          />
        ) : (
          // One part: the post as it reads in a feed, without a thread's "1/1".
          <div className="flex gap-3">
            {(item.socialConnectionUsername || item.socialConnectionDisplayName || item.socialConnectionAvatarUrl) && (
              <PlatformAvatar
                platform={item.socialConnectionPlatform}
                avatarUrl={item.socialConnectionAvatarUrl}
                username={item.socialConnectionUsername}
                displayName={item.socialConnectionDisplayName}
                size={36}
                className="size-9 shrink-0"
              />
            )}
            <div className="flex min-w-0 flex-1 flex-col gap-2">
              {(item.socialConnectionUsername || item.socialConnectionDisplayName) && (
                <span className="ltr-run truncate text-sm font-semibold text-foreground">
                  {atHandle(item.socialConnectionUsername, item.socialConnectionPlatform, item.socialConnectionDisplayName)}
                </span>
              )}
              <p className="max-w-[34rem] whitespace-pre-wrap text-[14px] leading-snug text-foreground [overflow-wrap:anywhere]">
                {parts[0].content}
              </p>
              {parts[0].media.length > 0 && <MediaGallery media={parts[0].media} platform={mediaPlatform} />}
            </div>
          </div>
        )}
      </div>
      {rows.length > 0 && (
        <ul data-testid="post-peek-accounts" className={cn(FILL, "flex flex-col divide-y divide-line2 border-y border-line2")}>
          {rows.map((r) => {
            const failure =
              r.status === "failed" ? scheduledFailureMessage(r.failureCode, r.mediaReason, intl.formatMessage) : null;
            // A published thread whose chain stopped part-way (the grid card has no hint to say it).
            const stopped = stoppedPartwayMessage(r, intl.formatMessage);
            return (
              <li key={r.id} data-row-id={r.id} className="flex flex-col gap-0.5 py-1.5">
                <div className="flex min-w-0 items-center gap-2">
                  <PlatformAvatar
                    platform={r.socialConnectionPlatform}
                    avatarUrl={r.socialConnectionAvatarUrl}
                    username={r.socialConnectionUsername}
                    displayName={r.socialConnectionDisplayName}
                    size={18}
                  />
                  <span className="ltr-run min-w-0 flex-1 truncate text-[12px] text-dim">
                    {atHandle(r.socialConnectionUsername, r.socialConnectionPlatform, r.socialConnectionDisplayName)}
                  </span>
                  <CardStatusBadge item={r} isDraft={false} overdue={isOverdue(r, now)} className="shrink-0" />
                </div>
                {failure && (
                  <p data-testid="post-peek-failure" className="pl-[26px] text-[11.5px] leading-snug text-block-text">
                    {failure}
                  </p>
                )}
                {r.status === "publishing" && r.nextPart && (
                  <p data-testid="post-peek-next-part" className="pl-[26px] text-[11.5px] leading-snug text-spot-2-text">
                    {partsOutLabel(r.nextPart, intl)} · <NextPartWhen at={r.nextPart.at} />
                  </p>
                )}
                {r.status === "published" && r.nextPart && (
                  <p data-testid="post-peek-comment-waits" className="pl-[26px] text-[11.5px] leading-snug text-dim">
                    <NextPartWhen at={r.nextPart.at} comment />
                  </p>
                )}
                {stopped && (
                  <p data-testid="post-peek-stopped" className="pl-[26px] text-[11.5px] leading-snug text-block-text">
                    {stopped}
                  </p>
                )}
              </li>
            );
          })}
        </ul>
      )}
      <div data-testid="post-peek-actions" className="sticky -bottom-3 -mx-3 -mb-3 flex flex-wrap items-center gap-1.5 border-t border-line2 bg-card px-3 py-2.5">
        <button type="button" data-testid="post-peek-open" onClick={onOpen} className={action}>
          <Pencil />
          {intl.formatMessage({ id: "calendar.card_menu.open", defaultMessage: "Open" })}
        </button>
        {onPublishNow && (
          <button type="button" data-testid="post-peek-publish-now" onClick={onPublishNow} className={action}>
            <Send />
            {intl.formatMessage({ id: "posts.card.publish_now_menu", defaultMessage: "Publish now…" })}
          </button>
        )}
        {retry && (
          <button type="button" data-testid="post-peek-retry" disabled={retry.busy} onClick={retry.start} className={action}>
            <RefreshCw />
            {intl.formatMessage({ id: "calendar.post_actions.retry", defaultMessage: "Retry" })}
          </button>
        )}
        {stopRows.map(({ r, delivery }) => (
          <button key={r.id} type="button" data-testid="post-peek-stop" onClick={() => onStop?.(delivery)} className={action}>
            <CircleStop />
            {stopWaitingLabel(intl, delivery, rows.length > 1)}
          </button>
        ))}
        {onReschedule && (
          <button type="button" data-testid="post-peek-reschedule" onClick={onReschedule} className={action}>
            <CalendarClock />
            {intl.formatMessage({ id: "calendar.card_menu.reschedule_quick", defaultMessage: "Reschedule…" })}
          </button>
        )}
        <button type="button" data-testid="post-peek-duplicate" disabled={duplicateBusy} onClick={onDuplicate} className={action}>
          <Copy />
          {intl.formatMessage({ id: "calendar.card_menu.duplicate", defaultMessage: "Duplicate" })}
        </button>
        <CardPostLinks item={item} source="calendar_peek" rowClassName={action} testIdPrefix="post-peek" />
        {/* An archived post goes out nowhere: no preview to share; it goes Back to Draft. */}
        {archived ? (
          del.restore && (
            <button type="button" data-testid="post-peek-restore" disabled={del.busy} onClick={del.restore.start} className={action}>
              <ArrowLeft />
              {del.restore.label}
            </button>
          )
        ) : (
          <label data-testid="post-peek-share" className={cn(action, "cursor-pointer")}>
            <SharePreviewButton postId={item.postId} className="grid size-3.5 shrink-0 place-items-center [&_svg]:size-3.5 [&_svg]:stroke-2" />
            <span>{intl.formatMessage({ id: "share_preview.button", defaultMessage: "Share preview" })}</span>
          </label>
        )}
        {del.kind && (
          <button
            type="button"
            data-testid="post-peek-delete"
            disabled={del.busy}
            onClick={del.start}
            className={cn(action, del.kind !== "drafts" && "text-block-text hover:border-destructive")}
          >
            {/* Cancel schedule and Move to Drafts are neutral, never a red trash: nothing is deleted. */}
            {del.cancels ? <CalendarX2 /> : del.kind === "drafts" ? <ArrowLeft /> : <Trash2 />}
            {del.label}
          </button>
        )}
      </div>
    </div>
  );
}
