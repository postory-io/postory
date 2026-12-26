"use client";
import React, { useEffect, useId, useMemo, useRef, useState, type FocusEvent, type PointerEvent, type ReactNode } from "react";
import { useDraggable } from "@dnd-kit/core";
import { Reply } from "lucide-react";
import { useIntl } from "react-intl";
import { Popover, PopoverAnchor, PopoverContent } from "@/components/ui/popover";
import { NextPartWhen } from "@/components/post/NextPartWhen";
import { partsOutLabel } from "@/lib/nextPart";
import { PUBLISH_BATCH_FINISHED_EVENT } from "@/components/post/publishing/publishingContext";
import { StopWaitingDialog } from "@/components/post/StopWaitingDialog";
import { ReplyTargetLine } from "@/components/post/ReplyTargetLine";
import { atHandle } from "@/lib/platformNames";
import { cn } from "@/lib/utils";
import type { WaitingDelivery } from "@/services/platformDeletions";
import type { PostFeedPatch } from "@/lib/calendarPostPatch";
import type { CalendarPostItem } from "@/types/calendar";
import type { PostLabel } from "@/types/postLabel";
import { useLiveLabels } from "@/components/labels/usePostLabels";
import { CALENDAR_CARD_INTERACTIVE } from "../cardChrome";
import { canMoveItem } from "../move/dropTime";
import { boxOf, PEEK_PADDING, peekFrame, peekPlacement, type PeekFrame, type PeekPlacement } from "../move/peekPlacement";
import { useAnyMoving, useCalendarMoveApi, useIsMoving, useIsSaving } from "../move/moveStore";
import { rowsOf } from "@/lib/calendarGroups";
import { PostPeek } from "../move/PostPeek";
import { QuickReschedule } from "../move/QuickReschedule";
import { formatClockParts } from "../timeFormat";
import { CardAccountRows } from "./CardAccountRows";
import { CardActionsMenu } from "./CardActionsMenu";
import { CardAvatars, CardNetworks } from "./CardAvatars";
import { CardGlyphs, CardNotes } from "./CardDetails";
import { CardMediaBlock, CardMediaThumb } from "./CardMedia";
import { CardPostTypeBadge, useCardPostType } from "./CardPostType";
import { ClientReviewBadge } from "@/components/review/ClientReviewBadge";
import { CardSourceHeader, CardSourceMark } from "./CardSource";
import { resolvePostSource } from "./postSource";
import { CardStatusIcon } from "./CardStatusIcon";
import { cardStatusKind, cardStatusTitle } from "./cardStatus";
import { usePostCardState } from "./usePostCardState";
import { useCardDelete } from "./useCardDelete";
import { useCardPublishNow } from "./useCardPublishNow";
import { useDirectRetry } from "./useDirectRetry";
import { useDuplicatePost } from "./useDuplicatePost";
import { useCalendarCards } from "../calendarCardsContext";

/**
 * How much room a card has, set by its view:
 * - `card` — Week: a social post in small, media forward.
 * - `row` — Month and a crowded Week hour: one line (source, time, text, networks, status).
 * - `rich` — Day: large media, four lines, every note and the inline actions.
 * Within each, container queries tune it to the column's real width.
 */
export type CalendarPostCardLayout = "card" | "row" | "rich";

interface Props {
  /** One delivery, or a group of them (`calendarGroups`: `rows`). */
  item: CalendarPostItem;
  layout?: CalendarPostCardLayout;
  /** In a calendar grid (`CalendarMoveProvider`) a card can be picked up and
   *  peeked at; the drag's own lifted copy passes false. */
  draggable?: boolean;
  onClick: (item: CalendarPostItem) => void;
  /** Wires the inline actions (Day) and the menu's refresh; the patch names
   *  what changed so the feed repaints the row at once. */
  onChanged?: (patch?: PostFeedPatch) => void;
  /** Duplicate's opener for the new draft. */
  onDuplicate?: (newPostId: string) => void;
  /** A Month row: two network logos at most, its thumbnail only where the cell is wide. */
  oneLine?: boolean;
  className?: string;
}

/** The "⋯" shows on hover, focus and an open menu, and always on touch. */
const MENU_REVEAL =
  "opacity-0 group-hover:opacity-100 group-focus-within:opacity-100 focus-visible:opacity-100 [@media(hover:none)]:opacity-100";

/** A pointer resting this long on a card opens its peek. */
export const PEEK_DELAY_MS = 400;
/** Leaving the card for its peek has this long to arrive. */
const PEEK_LEAVE_MS = 150;

/** Children of the card that are their own control: resting on them is not a peek.
 *  A glyph with a hint answers with its hint instead. */
const OWN_CONTROL = "button, a, input, label, [data-testid=card-actions-trigger], [data-slot=tooltip-trigger]";

/** Links, mentions and tags in the copy, set dimmer than the words around them. */
const TOKEN = /(https?:\/\/\S+|www\.\S+|[@#][\p{L}\p{N}_.]*[\p{L}\p{N}_])/u;

function PostText({ text, className }: { text: string; className?: string }) {
  const parts = text.split(new RegExp(TOKEN.source, "gu"));
  return (
    <p dir="auto" data-testid="card-text" className={cn("min-w-0 [overflow-wrap:anywhere]", className)}>
      {parts.map((part, i) =>
        i % 2 === 1 ? (
          <span key={i} className="text-foreground-tertiary">
            {part}
          </span>
        ) : (
          part
        ),
      )}
    </p>
  );
}

function CalendarPostCardInner({
  item: itemProp,
  layout = "card",
  draggable = true,
  oneLine = false,
  onClick,
  onChanged,
  onDuplicate,
  className,
}: Props) {
  const intl = useIntl();
  // Tags changed from the card's menu repaint at once; the feed's next item
  // (its refetch) takes over from there.
  const [labelsOverride, setLabelsOverride] = useState<{ for: CalendarPostItem; labels: PostLabel[] } | null>(null);
  const heldLabels = labelsOverride && labelsOverride.for === itemProp ? labelsOverride.labels : itemProp.labels;
  // A tag renamed, recoloured or deleted in this page shows so at once (usePostLabels' edits).
  const liveLabels = useLiveLabels(heldLabels);
  const item = useMemo(
    () => (liveLabels === itemProp.labels ? itemProp : { ...itemProp, labels: liveLabels }),
    [itemProp, liveLabels],
  );
  const state = usePostCardState(item);
  const { isDraft, archived, unscheduled, published, muted, overdue, media } = state;
  const { mediaFirst, typeName, fallbackText } = useCardPostType(item);
  // The approval badge only while the post can still go out (a draft, a row
  // waiting to send): a published or archived card has no review to act on.
  const review = isDraft || (!unscheduled && rowsOf(item).some((r) => r.status === "pending" || r.status === "reminded"))
    ? item.clientReview
    : undefined;

  // Moving: a grid's card registers with the drag layer under its own key (one
  // post can be on screen twice, in its cell and in the cell's "+N").
  const moveApi = useCalendarMoveApi();
  const cardKey = useId();
  const inGrid = !!moveApi && draggable;
  const movable = canMoveItem(item);
  // A move or Undo of one of its rows is on its way: the card says so and does
  // not move again until the server answers (useCalendarMove).
  const saving = useIsSaving(rowsOf(item).map((r) => r.id));
  const { setNodeRef, listeners, attributes } = useDraggable({
    id: cardKey,
    data: { item: itemProp },
    disabled: !inGrid || saving,
  });
  const moving = useIsMoving(cardKey);
  const anyMoving = useAnyMoving();
  // A `?focus=` link's post blinks once it is in view (`useCalendarFocus`).
  const { focusedPostId } = useCalendarCards();
  const focused = !!focusedPostId && focusedPostId === item.postId;

  // The peek (hover 400 ms, keyboard focus 400 ms, a tap on touch) and the
  // quick reschedule share one popover anchored on the card.
  const [panel, setPanel] = useState<null | "peek" | "reschedule">(null);
  // The one account's row a Day line's "Reschedule" moves; null: the whole card.
  const [rescheduleRow, setRescheduleRow] = useState<CalendarPostItem | null>(null);
  // The peek was opened from the keyboard ("P"): the focus goes in, and Esc brings it back.
  const peekKeyboard = useRef(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  // A group's account line runs Publish now (the approval read, its confirms):
  // the card keeps its peek shut as it does for the menu.
  const [rowFlows, setRowFlows] = useState(0);
  const del = useCardDelete(item, onChanged, () => onClick(item));
  // The peek's Publish now; its flow holds the peek shut too.
  const { canPublishNow, publishNow } = useCardPublishNow(item, del.delivery, () => onClick(item));
  // The peek's Stop: its confirm outlives the peek.
  const [stopping, setStopping] = useState<WaitingDelivery | null>(null);
  const held = menuOpen || !!stopping || rowFlows > 0 || del.delivery.publishFlow;
  // Where the panel opens, measured as it opens (peekPlacement).
  const [placement, setPlacement] = useState<PeekPlacement>({ side: "right", align: "start" });
  const [frame, setFrame] = useState<PeekFrame | null>(null);
  const shown = panel === "reschedule" || (panel === "peek" && !anyMoving && !held);
  /** Measure the card and its calendar where it is now, as a panel opens. */
  const place = () => {
    if (!rootRef.current) return;
    const f = peekFrame(rootRef.current);
    setFrame(f);
    setPlacement(peekPlacement(boxOf(rootRef.current), f.box, window.innerWidth));
  };
  const openPanel = (p: "peek" | "reschedule") => {
    place();
    setPanel(p);
  };
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pointerType = useRef("mouse");
  const peekByFocus = useRef(false);
  const clearTimer = () => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
  };
  const peekSoon = () => {
    clearTimer();
    timer.current = setTimeout(() => {
      timer.current = null;
      place();
      setPanel((p) => p ?? "peek");
    }, PEEK_DELAY_MS);
  };
  const unpeekSoon = () => {
    clearTimer();
    timer.current = setTimeout(() => {
      timer.current = null;
      setPanel((p) => (p === "peek" ? null : p));
    }, PEEK_LEAVE_MS);
  };
  useEffect(() => () => {
    if (timer.current) clearTimeout(timer.current);
  }, []);
  // A drag or the "⋯" menu takes over from a peek.
  if (panel === "peek" && (anyMoving || held)) setPanel(null);

  const refresh = () => {
    if (onChanged) onChanged();
    else window.dispatchEvent(new CustomEvent(PUBLISH_BATCH_FINISHED_EVENT, { detail: { postId: item.postId } }));
  };
  const dup = useDuplicatePost(item, { onDuplicate, refresh, onDone: () => setPanel(null) });
  // A failed Publish now: the peek retries it.
  const directRetry = useDirectRetry(item, onChanged, () => setPanel(null));
  const reschedule =
    inGrid && movable && !unscheduled && !saving
      ? () => {
          setRescheduleRow(null);
          openPanel("reschedule");
        }
      : undefined;
  // A Day line's "Reschedule": that row alone, when it can move; else the
  // composer on that row's account (never the group's first).
  const rescheduleOne = (row: CalendarPostItem) => {
    if (saving) return;
    if (inGrid && canMoveItem(row)) {
      setRescheduleRow(row);
      openPanel("reschedule");
    } else onClick(row);
  };
  const clock = formatClockParts(item.startTime, intl.locale);
  // A narrow Week card drops the meridiem: the hour rail beside it says it.
  // A Month row has no rail, so it always keeps it (8:30 AM is not 8:30 PM).
  const time = clock.time ? (
    <>
      {clock.time}
      {clock.meridiem && (
        <span className={cn(layout === "card" && "@max-[9.5rem]:hidden")}>
          {" "}
          {clock.meridiem}
        </span>
      )}
    </>
  ) : (
    "—"
  );
  const text = item.contentPreview || fallbackText || intl.formatMessage({ id: "calendar.card.empty", defaultMessage: "No text" });
  // A row has no room for the reply line: the glyph says it, by name.
  const replyAuthor = item.replyTo?.author?.trim();
  const replyLabel = !item.replyTo
    ? null
    : replyAuthor
      ? intl.formatMessage({ id: "post_card.replying_to", defaultMessage: "Replying to @{author}" }, { author: replyAuthor })
      : intl.formatMessage({ id: "post_card.replying_to_unknown", defaultMessage: "Replying to a reply on X" });

  // The status is the icon at the card's foot, its word and why on hover. A
  // group card carries its worst row's (toGroupItem).
  const statusKind = cardStatusKind(item, isDraft, overdue);
  const statusTitle = cardStatusTitle(statusKind, item, intl);
  const statusIcon = (size: number) => (
    <CardStatusIcon kind={statusKind} failureCode={item.failureCode} title={statusTitle} size={size} />
  );
  const timeEl = clock.time ? (
    <span data-testid="card-time" className="shrink-0 font-mono text-[10.5px] font-medium tabular-nums text-dim @max-[6.25rem]:tracking-tighter">
      {time}
    </span>
  ) : null;
  // Part-way out, beside the time: "1/2" on a one-line row, the whole of it where the card has lines.
  const waiting = statusKind === "publishing" ? item.nextPart : undefined;
  // Out, with a comment added to it still to go.
  const comment = statusKind === "published" ? item.nextPart : undefined;
  // The "⋯" sits at the source header's right; a post whose
  // source has no header keeps it at the foot's end.
  const hasHeader = !!resolvePostSource(item, intl);
  const menu = (
    <CardActionsMenu
      item={item}
      onOpen={() => onClick(itemProp)}
      onDuplicate={onDuplicate}
      onChanged={onChanged}
      onLabelsChange={(labels) => setLabelsOverride({ for: itemProp, labels })}
      onReschedule={reschedule}
      del={del}
      onOpenChange={(open) => {
        setMenuOpen(open);
        if (open) clearTimer();
      }}
      triggerClassName={cn(
        // Day's card keeps its moves in sight; Week's shows them on
        // hover, focus and touch.
        layout === "rich" ? "opacity-100" : MENU_REVEAL,
        hasHeader
          ? // In the header's ink: 24px, 28px to a finger (the header grows with it).
            "-mr-1.5 size-6 pointer-coarse:size-7 rounded-md border-transparent bg-transparent text-current hover:border-transparent hover:bg-black/10"
          : "size-8 pointer-coarse:size-11 border-transparent bg-transparent text-dim hover:border-line2 hover:text-foreground",
      )}
    />
  );
  const networks = (size: number, max: number, className?: string) => (
    <CardNetworks rows={state.rows} extra={state.extraTargets} size={size} max={max} className={className} />
  );
  const textTone = cn(
    "text-foreground",
    // A failure the account got later is history, as a published row
    // and an archived post are.
    (published || archived || (!unscheduled && item.status === "superseded")) && "text-foreground-tertiary",
    muted && "text-foreground-tertiary line-through",
  );

  let body: ReactNode;
  if (layout === "row") {
    body = (
      // One line: the source, the time, the copy, the networks and the status.
      // A narrow row (a Week column, a Month cell) takes two: the source, the
      // time and the status, then the copy and the networks.
      // No "⋯" of its own (a row has no room for a 32px button):
      // the row is the target, and its peek — on hover, "P" or a tap — carries
      // its moves (Open, Publish now…, Reschedule…, Duplicate, Share preview,
      // Archive/Remove); the rest (Retry, Tags) are the composer's, behind Open.
      <div className="flex min-h-[24px] min-w-0 flex-wrap items-center gap-x-1.5 gap-y-0.5 py-0.5 pl-1 pr-1 pointer-coarse:min-h-11 @max-[9.5rem]:gap-x-1 @max-[6.25rem]:gap-x-0.5 @max-[6.25rem]:px-0.5">
        {/* A tablet's Week or Month column: the time and the status alone fill the first line. */}
        <span className="contents @max-[6.25rem]:hidden"><CardSourceMark item={item} size={15} /></span>
        {timeEl}
        {waiting && (
          <span data-testid="card-parts-out" aria-hidden className="shrink-0 font-mono text-[10.5px] font-semibold tabular-nums text-spot-2-text">
            {waiting.published}/{waiting.parts}
          </span>
        )}
        <CardPostTypeBadge name={typeName} className="@max-[11rem]:hidden" />
        <ClientReviewBadge review={review} wordClassName="@max-[16rem]:hidden" />
        {replyLabel && <Reply className="size-3 shrink-0 text-spot-text" aria-label={replyLabel} role="img" />}
        {/* A network that leads with media (Instagram) shows its thumbnail before the
            words, and keeps it where a narrow row drops the text's thumbnail. */}
        {mediaFirst && media.length > 0 && (
          <CardMediaThumb media={media} className="size-6 @max-[12rem]:hidden" />
        )}
        {/* Narrow: a break after the status starts the second line. */}
        <span aria-hidden className="hidden h-0 basis-full @max-[12rem]:order-3 @max-[12rem]:block" />
        <span dir="auto" className={cn("min-w-0 flex-1 truncate text-[11.5px] leading-snug @max-[12rem]:order-4", textTone)}>{text}</span>
        <CardGlyphs item={item} state={state} className="shrink-0 @max-[14rem]:hidden" />
        {!mediaFirst && media.length > 0 && (
          <CardMediaThumb media={media} className={cn("size-6", oneLine ? "@max-[12rem]:hidden" : "@max-[11rem]:hidden")} />
        )}
        {/* A narrow Month cell: one logo and "+N", so the copy keeps its room. */}
        {oneLine ? (
          <>
            {networks(13, 2, "@max-[12rem]:order-5 @max-[10rem]:hidden")}
            {networks(13, 1, "hidden @max-[10rem]:order-5 @max-[10rem]:inline-flex")}
          </>
        ) : (
          networks(13, 2, "@max-[12rem]:order-5")
        )}
        {/* Narrow: the status closes the first line, after the source and the time. */}
        <span className="inline-flex shrink-0 @max-[12rem]:order-2 @max-[12rem]:ml-auto">{statusIcon(16)}</span>
      </div>
    );
  } else {
    const rich = layout === "rich";
    // Every view's card is the same face: its moves are the "⋯"'s, never a row of icons here.
    // A draft with no account yet says so beside its glyph, while the card has room.
    const noAccount =
      !state.extraTargets && state.rows.every((r) => !r.socialConnectionId && !r.socialConnectionUsername);
    // The foot: the accounts' avatars at the left, the time and the status at
    // the right: up to three, then "+N" (five on Day).
    const foot = (
      <div data-testid="card-foot" className="flex min-w-0 items-center gap-1.5 @max-[6.25rem]:flex-wrap @max-[6.25rem]:gap-y-1">
        <CardAvatars rows={state.rows} extra={state.extraTargets} size={rich ? 24 : 20} max={rich ? 5 : 3} />
        <CardPostTypeBadge name={typeName} className={cn(!rich && "@max-[11rem]:hidden")} />
        <ClientReviewBadge review={review} wordClassName={cn(!rich && "@max-[13rem]:hidden")} />
        {noAccount && (
          <span data-testid="card-no-account-word" className="min-w-0 truncate text-[11px] text-dim @max-[11rem]:hidden">
            {intl.formatMessage({ id: "common.no_account", defaultMessage: "No channel" })}
          </span>
        )}
        {rich && state.rows.length === 1 && !unscheduled && (
          <span className="ltr-run min-w-0 truncate text-[11.5px] text-dim">
            {atHandle(item.socialConnectionUsername, item.socialConnectionPlatform, item.socialConnectionDisplayName)}
          </span>
        )}
        <span className="ml-auto inline-flex shrink-0 items-center gap-1.5">
          {timeEl}
          {statusIcon(rich ? 20 : 18)}
        </span>
        {!hasHeader && menu}
      </div>
    );
    // With media the copy is a line under it (more on Day); without, it takes the space.
    const lines = media.length
      ? rich
        ? "line-clamp-4 text-[13px]"
        : "line-clamp-1 text-[11.5px]"
      : rich
        ? "line-clamp-4 text-[14px]"
        : "line-clamp-4 text-[12px] @max-[10rem]:line-clamp-3";
    const copy = (
      <div className="flex min-w-0 flex-col gap-1">
        <ReplyTargetLine compact replyTo={item.replyTo} />
        <PostText text={text} className={cn("leading-snug", lines, textTone)} />
        {waiting && (
          <span data-testid="card-next-part" className="text-[11px] font-medium leading-snug text-spot-2-text">
            {partsOutLabel(waiting, intl)} · <NextPartWhen at={waiting.at} />
          </span>
        )}
        {comment && (
          <span data-testid="card-comment-waits" className="text-[11px] font-medium leading-snug text-dim">
            <NextPartWhen at={comment.at} comment />
          </span>
        )}
        <CardGlyphs item={item} state={state} words notes={rich} labelDots={false} />
      </div>
    );
    const header = <CardSourceHeader item={item} end={menu} className="h-7" />;
    body = rich ? (
      <>
        {header}
        <div className="flex flex-col gap-2 p-2.5">
          {/* A Day grid cell (21rem and up): copy left, media right; narrower: media, then the copy. */}
          <div className="flex min-w-0 flex-col gap-2 @[21rem]:flex-row @[21rem]:items-start">
            <div className="flex min-w-0 flex-1 flex-col gap-1.5">
              {copy}
              <CardNotes item={item} state={state} />
            </div>
            {media.length > 0 && (
              <CardMediaBlock
                media={media}
                // Stacked (a phone), the media leads under the header, as on a Week card.
              className={cn("order-first rounded-md @[21rem]:w-36 @[21rem]:shrink-0 @[30rem]:w-44", !mediaFirst && "@[21rem]:order-none")}
              />
            )}
          </div>
          {foot}
          {state.group && (
            <CardAccountRows
              rows={state.rows}
              onChanged={onChanged}
              onDuplicate={onDuplicate}
              onReschedule={rescheduleOne}
              onOpen={onClick}
              onPublishFlowChange={(on) => {
                setRowFlows((n) => Math.max(0, n + (on ? 1 : -1)));
                if (on) clearTimer();
              }}
            />
          )}
        </div>
      </>
    ) : (
      <>
        {header}
        {media.length > 0 && <CardMediaBlock media={media} className="max-h-36" />}
        <div className="flex flex-col gap-1.5 px-2 pb-1.5 pt-1.5">
          {copy}
          {foot}
        </div>
      </>
    );
  }

  // A dialog or menu the card opened is portalled out of it, yet React hands
  // its pointer events to the card: a move over a closing confirm is no rest
  // on the card (the peek opened ~0.7 s after Keep scheduled).
  const outside = (e: PointerEvent<HTMLDivElement>) => !e.currentTarget.contains(e.target as Node);
  const onPointerEnter = (e: PointerEvent<HTMLDivElement>) => {
    pointerType.current = e.pointerType;
    if (e.pointerType !== "mouse" || !inGrid || anyMoving || held || outside(e)) return;
    if (panel === "peek") clearTimer();
    else if (panel === null) peekSoon();
  };
  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    if (e.pointerType !== "mouse" || !inGrid || panel !== null || anyMoving || held || outside(e)) return;
    const onControl = (e.target as Element).closest?.(OWN_CONTROL) && e.target !== e.currentTarget;
    if (onControl) clearTimer();
    else if (!timer.current) peekSoon();
  };
  const onPointerLeave = (e: PointerEvent<HTMLDivElement>) => {
    if (e.pointerType !== "mouse") return;
    if (panel === "peek") unpeekSoon();
    else clearTimer();
  };
  const onFocus = (e: FocusEvent<HTMLDivElement>) => {
    if (e.target !== e.currentTarget || !inGrid || panel !== null) return;
    let keyboard = false;
    try {
      keyboard = e.currentTarget.matches(":focus-visible");
    } catch {
      keyboard = false;
    }
    if (!keyboard) return;
    peekByFocus.current = true;
    peekSoon();
  };
  const onBlur = (e: FocusEvent<HTMLDivElement>) => {
    if (e.target !== e.currentTarget || !peekByFocus.current) return;
    peekByFocus.current = false;
    clearTimer();
    setPanel((p) => (p === "peek" ? null : p));
  };

  /** The first control in an open panel takes the focus. */
  const focusFirstAction = (panelEl: HTMLElement) => {
    panelEl.querySelector<HTMLElement>("button:not([disabled]), a[href], [tabindex]:not([tabindex='-1'])")?.focus();
  };

  const root = (
    // A div (not a button) so the menu and inline controls nest real buttons.
    <div
      ref={(el) => {
        setNodeRef(el);
        rootRef.current = el;
      }}
      {...(inGrid ? listeners : undefined)}
      aria-describedby={inGrid ? attributes["aria-describedby"] : undefined}
      role="button"
      tabIndex={0}
      data-testid="calendar-post-card"
      data-post-id={item.id}
      data-card-post-id={item.postId}
      data-row-ids={state.group ? state.rows.map((r) => r.id).join(" ") : undefined}
      data-layout={layout}
      data-date={item.date}
      data-movable={inGrid ? movable : undefined}
      data-moving={moving || undefined}
      data-saving={saving || undefined}
      aria-busy={saving || undefined}
      onPointerDown={(e) => {
        pointerType.current = e.pointerType;
        clearTimer();
      }}
      onPointerEnter={onPointerEnter}
      onPointerMove={onPointerMove}
      onPointerLeave={onPointerLeave}
      onFocus={onFocus}
      onBlur={onBlur}
      onClick={(e) => {
        e.stopPropagation();
        // The release that ends a drag is not an "open".
        if (moveApi?.justDropped()) return;
        clearTimer();
        // Touch has no hover: a tap peeks, and the peek's Open is the composer.
        if (inGrid && pointerType.current === "touch") {
          openPanel("peek");
          return;
        }
        setPanel(null);
        onClick(item);
      }}
      onKeyDown={(e) => {
        if (e.target !== e.currentTarget) return;
        if (e.key === "Enter") {
          e.preventDefault();
          onClick(item);
        } else if (inGrid && (e.code === "KeyP" || e.key === "p" || e.key === "P") && !e.metaKey && !e.ctrlKey && !e.altKey) {
          // "P" (the physical key, so a Ukrainian layout's "…" too) opens the
          // peek with the focus in it, so its actions are reachable by Tab. A
          // peek already open (focus or hover) mounts no new autofocus: focus
          // its first action here.
          e.preventDefault();
          clearTimer();
          peekByFocus.current = false;
          peekKeyboard.current = true;
          if (panel === "peek" && panelRef.current) focusFirstAction(panelRef.current);
          else openPanel("peek");
        } else if (e.key === " ") {
          e.preventDefault();
          clearTimer();
          setPanel(null);
          // Space picks the card up for the arrow keys; outside a grid it opens.
          if (!inGrid || !moveApi) onClick(item);
          else if (!saving) moveApi.pickUp(itemProp, cardKey);
        }
      }}
      className={cn(
        "@container group relative flex w-full min-w-0 cursor-pointer flex-col overflow-hidden rounded-lg border text-left",
        CALENDAR_CARD_INTERACTIVE,
        // A hold on touch picks the card up: no text selection or callout under it.
        inGrid && "touch-manipulation select-none [-webkit-touch-callout:none]",
        // No delivery on it (a draft, an archived post): dashed.
        unscheduled ? "border-dashed border-line2 bg-background" : "border-line2 bg-card",
        // Waiting to go out: a faint lime rule, as in a user's calendar animation.
        statusKind === "scheduled" && "border-spot-text/40",
        !unscheduled && item.status === "failed" && "border-block ring-1 ring-block",
        !unscheduled && overdue && "border-wait ring-1 ring-wait",
        (published || archived || (!unscheduled && item.status === "superseded")) && "opacity-75 [&_[data-testid=card-media]]:grayscale",
        muted && "opacity-70",
        moving && "opacity-40",
        saving && "cursor-progress opacity-70",
        focused && "animate-glow-focus",
        className,
      )}
    >
      {body}
    </div>
  );

  if (!inGrid) return (
    <>
      {root}
      {del.dialogs}
    </>
  );
  return (
    <>
      <Popover
        open={shown}
        onOpenChange={(open) => {
          if (!open) setPanel(null);
        }}
      >
        <PopoverAnchor asChild>{root}</PopoverAnchor>
        <PopoverContent
          ref={panelRef}
          side={placement.side}
          align={placement.align}
          sideOffset={placement.overlay?.sideOffset ?? 4}
          avoidCollisions={!placement.overlay}
          // Never cut off: inside the calendar's viewport and grid (right of the
          // app's and the Channels panels) and under its toolbar (peekFrame).
          collisionBoundary={frame?.boundary}
          collisionPadding={frame?.padding ?? PEEK_PADDING}
          data-testid={panel === "peek" ? "post-peek-popover" : "quick-reschedule-popover"}
          className={cn(
            "p-3",
            panel === "peek" &&
              "w-max min-w-[min(22rem,var(--radix-popover-content-available-width))] max-w-[min(calc(100vw-1rem),var(--radix-popover-content-available-width))] max-h-[min(34rem,var(--radix-popover-content-available-height))] overflow-y-auto overflow-x-hidden",
            // Held to the room Radix measures there, scrolling: never past the window.
            panel === "reschedule" &&
              "w-auto max-w-[min(calc(100vw-1rem),var(--radix-popover-content-available-width))] max-h-[var(--radix-popover-content-available-height)] overflow-y-auto overflow-x-hidden",
          )}
          // A peek by hover or focus never takes the focus; one opened with
          // "P" does, and gives it back to the card as it closes. It closes on
          // a press outside or Esc, never because the focus moved.
          onOpenAutoFocus={(e) => {
            if (panel === "peek" && !peekKeyboard.current) e.preventDefault();
          }}
          onCloseAutoFocus={(e) => {
            if (!peekKeyboard.current) return;
            peekKeyboard.current = false;
            e.preventDefault();
            rootRef.current?.focus();
          }}
          onFocusOutside={(e) => e.preventDefault()}
          onPointerEnter={() => {
            if (panel === "peek") clearTimer();
          }}
          onPointerLeave={(e) => {
            if (panel === "peek" && e.pointerType === "mouse") unpeekSoon();
          }}
          // Portaled, yet React bubbles its events to the card: keep a click
          // here from opening the composer behind it.
          onClick={(e) => e.stopPropagation()}
          onKeyDown={(e) => e.stopPropagation()}
        >
          {panel === "peek" && (
            <PostPeek
              item={item}
              onOpen={() => {
                setPanel(null);
                onClick(item);
              }}
              onPublishNow={canPublishNow ? () => {
                setPanel(null);
                publishNow();
              } : undefined}
              onReschedule={reschedule}
              retry={directRetry && { busy: directRetry.busy, start: () => void directRetry.start() }}
              onStop={(delivery) => {
                setPanel(null);
                setStopping(delivery);
              }}
              onDuplicate={() => void dup.duplicate()}
              duplicateBusy={dup.busy}
              del={{
                ...del,
                start: (e) => {
                  setPanel(null);
                  del.start(e);
                },
                restore: del.restore && {
                  label: del.restore.label,
                  start: (e) => {
                    setPanel(null);
                    void del.restore?.start(e);
                  },
                },
              }}
            />
          )}
          {panel === "reschedule" && moveApi && (
            <QuickReschedule
              item={rescheduleRow ?? itemProp}
              onMove={(at) => moveApi.move(rescheduleRow ?? itemProp, at)}
              onClose={() => setPanel(null)}
            />
          )}
        </PopoverContent>
      </Popover>
      {del.dialogs}
      {stopping && (
        <span onClick={(e) => e.stopPropagation()} onKeyDown={(e) => e.stopPropagation()} className="contents">
          <StopWaitingDialog
            postId={item.postId}
            delivery={stopping}
            onOpenChange={(open) => { if (!open) setStopping(null); }}
            onStopped={refresh}
          />
        </span>
      )}
    </>
  );
}

export const CalendarPostCard = React.memo(CalendarPostCardInner);
