"use client";

import { ArrowUpRight, CalendarClock } from "lucide-react";
import { useIntl } from "react-intl";

import { StatusDot } from "@/components/studio/chassis";
import { formatSlotTime, placementNetworks } from "@/components/studio/workspace/placementText";
import type { ActionReceiptKind, ActionReceiptView, StudioAccountRef } from "@/components/studio/workspace/types";
import type { PublishTaskStatus } from "@/services/publish-tasks";
import type { ActionCard, ConnectorDecision, ReplySendItem } from "@/types/session";

import { ActionReceiptLine } from "./ActionReceiptLine";
import { ImageOfferLine, type ImageOfferActions } from "./ImageOfferLine";
import { ImageResultCard, type ImageCardActions } from "./ImageResultCard";
import { CarouselStrip, carouselGroups } from "./CarouselStrip";
import { PublishOfferBlock, PublishRefusalLine, PublishStatusLine } from "./PublishCards";
import { ReplyOfferCard } from "./ReplyOfferCard";
import { ReplyRefusalLine, ReplyStatusLine } from "./ReplyStatusLine";
import { ConnectorApprovalCard } from "./ConnectorApprovalCard";
import { SettingsChangeCard } from "./SettingsChangeCard";
import { SetupChangeCard } from "./SetupChangeCard";
import { SavedMediaCard } from "./SavedMediaCard";
import type { VideoCardActions } from "./videoCardParts";
import { VideoOfferLine } from "./VideoOfferLine";
import { VideoResultCard } from "./VideoResultCard";

const RECEIPT_KINDS: ReadonlySet<string> = new Set<ActionReceiptKind>([
  "queued", "scheduled", "draft_saved", "moved", "cancelled", "archived", "restored", "opened", "deleted", "published",
]);
/** Receipts a Cancel can still take back (a delivery queued, not yet out). */
const CANCELLABLE: ReadonlySet<string> = new Set(["queued", "scheduled", "moved"]);
const PACE_CODES: ReadonlySet<string> = new Set(["posting_too_often", "daily_post_limit", "duplicate_content"]);

export interface StudioActionCardsProps {
  cards: ActionCard[];
  sessionId?: string;
  accounts: StudioAccountRef[];
  /** The newest reply: only its offers are live (the server spends them with the next turn). */
  latest: boolean;
  disabled?: boolean;
  /** Cards whose Cancel or "Schedule at" the user used from here (`receiptKey`): that button is gone. */
  cancelled?: ReadonlySet<string>;
  /** Pace refusals whose "Schedule at" was used (`receiptKey`): the time that account now goes. */
  scheduledAt?: ReadonlyMap<string, string>;
  onOpenReceipt: (card: ActionCard) => void;
  onOpenPlan: (card: ActionCard) => void;
  onCancel: (card: ActionCard) => void;
  onScheduleAt: (card: ActionCard) => void;
  /** An image offer's Generate (the image turn) and Options… (the chat's AI image dialog); none = read-only. */
  imageOffers?: ImageOfferActions;
  /** A publish confirmation's Publish now: the click turn that spends its offer. */
  onPublishNow?: (card: ActionCard) => void;
  /** Offers a later click spent (their status shows under that reply): the card is gone. */
  spentOffers?: ReadonlySet<string>;
  /** The newest offer of each part of a video in parts: still live after later replies. */
  liveSeriesOffers?: ReadonlySet<string>;
  /** The offer whose Publish now was just pressed: its card shows Publishing while the turn runs. */
  publishingOffer?: string | null;
  /** An image turn's result (`kind: "image"`): its Edit, Regenerate, Try again; none = read-only. */
  imageActions?: ImageCardActions;
  /** Posts on the board now (an image card with none offers to write one). */
  postCount?: number;
  /** The board's posts in order: an image offer names the post it is for by its number. */
  postIds?: readonly string[];
  /** A reply card's Send, Cancel, and a sent card's Cancel of its queued replies; none = read-only. */
  replyActions?: ReplyCardActions;
  /** The reply offer whose Send was just pressed: its card shows Sending while the turn runs. */
  sendingReplyOffer?: string | null;
  /** A settings card's Undo; none = read-only. */
  onUndoSetting?: (card: ActionCard) => void;
  /** A post setup card's Undo (the chat's "undo"): live under the newest reply only; none = read-only. */
  onUndoSetup?: (card: ActionCard) => void;
  /** A post setup card's Show on card: the work panel on that post, at the changed account. */
  onShowSetup?: (card: ActionCard) => void;
  /** A publish status line's deliveries settled: the board re-reads its posts' state. */
  onPublishSettled?: () => void;
  /** The board posts going out now, by board post id and their draft's id (their placement). */
  goingPosts?: ReadonlySet<string>;
  /** A connector approval card's button; none = read-only. */
  onConnectorDecision?: (card: ActionCard, decision: ConnectorDecision, label: string) => void;
  /** The approval whose button was just pressed: its buttons wait while the turn runs. */
  decidingConnectorOffer?: string | null;
  /** A video offer's Generate and Options…, a made video's Add to post, Regenerate… and Delete; none = read-only. */
  videoActions?: VideoCardActions;
  /** A read-only view: the owner's delivery outcomes the session read returned; its publish
   * lines show these and never poll the viewer's own reads. */
  publishOutcomes?: readonly PublishTaskStatus[];
}

export interface ReplyCardActions {
  send: (card: ActionCard, replies: ReplySendItem[]) => void;
  dismiss: (card: ActionCard) => void;
  cancelQueued: (card: ActionCard, scheduledPostIds: string[]) => void;
}

/** The key a receipt's Cancel (or a refusal's "Schedule at") is remembered by: one per
 * account for a refusal, so scheduling one account leaves the others' buttons. */
export function receiptKey(card: ActionCard): string {
  return card.scheduledPostIds.join(",")
    || `${card.action}:${card.postId ?? card.sessionPostId ?? ""}:${card.connectionIds.join(",")}`;
}

/**
 * What a Studio reply's calendar actions did, under that reply: one
 * receipt line each ("Queued · Tue 9:30 · X, Bluesky · Cancel"), the Plan tab a
 * calendar view opened and a pace refusal's "Schedule at …"; a receipt naming its post
 * (`preview`) is a compact post card with where it stands now. Every line
 * opens the work panel where its post now sits. An image the
 * reply offers is an `ImageOfferLine`: its Generate sends the image turn, Options…
 * opens the chat's AI image dialog. An image turn's result (`image`) is its own card
 * (`ImageResultCard`).
 * Publish now asks first: the reply's one confirmation card (preview, price,
 * Publish now) is the only thing that publishes; its click's reply shows each
 * account's delivery until it settles.
 */
export function StudioActionCards({
  sessionId,
  cards,
  accounts,
  latest,
  disabled,
  cancelled,
  scheduledAt,
  onOpenReceipt,
  onOpenPlan,
  onCancel,
  onScheduleAt,
  imageOffers,
  onPublishNow,
  spentOffers,
  liveSeriesOffers,
  publishingOffer,
  imageActions,
  postCount = 0,
  postIds,
  replyActions,
  sendingReplyOffer,
  onUndoSetting,
  onUndoSetup,
  onShowSetup,
  onPublishSettled,
  goingPosts,
  onConnectorDecision,
  decidingConnectorOffer,
  videoActions,
  publishOutcomes,
}: StudioActionCardsProps) {
  const intl = useIntl();
  const { formatMessage } = intl;
  const day = (iso: string) => intl.formatDate(new Date(iso), { month: "short", day: "numeric" });
  const decks = carouselGroups(cards);

  return (
    <div className="flex w-full flex-col gap-0.5" data-testid="studio-action-cards">
      {cards.map((card, index) => {
        const key = `${card.kind}-${index}`;
        if (card.kind === "receipt" && card.action && RECEIPT_KINDS.has(card.action)) {
          // Where its deliveries stand now, when that changed since (read on load):
          // a settled one reads muted with no Cancel; its Cancel takes back only what
          // still stands at its time (one moved since by another action is that one's).
          const settled = !!card.current && card.current !== "moved";
          const cancellable = card.standingIds ?? card.scheduledPostIds;
          const view: ActionReceiptView = {
            id: receiptKey(card),
            kind: (card.current ?? card.action) as ActionReceiptKind,
            at: card.currentAt ?? card.at,
            accountIds: card.currentConnectionIds ?? card.connectionIds,
            times: card.currentTimes,
            outcomes: card.settledAccounts,
            postId: card.postId ?? "",
            undoable: !settled && CANCELLABLE.has(card.action) && cancellable.length > 0 && !cancelled?.has(receiptKey(card)),
            target: "plan",
            settled,
            preview: card.preview,
            status: card.current ? null : card.status,  // changed since: the line says where it stands
          };
          return (
            <ActionReceiptLine
              key={key}
              receipt={view}
              accounts={accounts}
              onOpen={() => onOpenReceipt(card)}
              onUndo={disabled ? undefined : () => onCancel(card)}
            />
          );
        }
        if (card.kind === "plan") {
          const what = card.focus === "slots"
            ? formatMessage({ id: "studio.card.plan_slots", defaultMessage: "Free slots" })
            : formatMessage({ id: "studio.card.plan_calendar", defaultMessage: "Plan" });
          const range = card.rangeFrom && card.rangeTo
            ? `${day(card.rangeFrom)} – ${day(new Date(new Date(card.rangeTo).getTime() - 1000).toISOString())}`
            : null;
          const text = [what, range].filter(Boolean).join(" · ");
          return (
            <div key={key} data-testid="action-plan-card" className="flex w-full max-w-[88%] items-center gap-3 py-1">
              <button
                type="button"
                onClick={() => onOpenPlan(card)}
                aria-label={formatMessage({ id: "studio.receipt.open", defaultMessage: "{action}. Show in the work panel" }, { action: text })}
                className="group/receipt flex min-w-0 cursor-pointer items-center gap-2 text-left"
              >
                <CalendarClock className="size-3 shrink-0 text-faint" aria-hidden />
                <span className="truncate text-[12.5px] text-dim transition-colors group-hover/receipt:text-ink" suppressHydrationWarning>
                  {text}
                </span>
                <ArrowUpRight className="size-3 shrink-0 text-faint transition-colors group-hover/receipt:text-spot-text" aria-hidden />
              </button>
            </div>
          );
        }
        const offersPlacing = card.kind === "publish_offer" || (card.kind === "failure" && !!card.code && PACE_CODES.has(card.code));
        if (offersPlacing && card.current && !(card.offerId && spentOffers?.has(card.offerId))) {
          // Its post was queued, scheduled or sent since (read on load): no live Publish now
          // or Schedule at again — the line says where the post stands now.
          return (
            <ActionReceiptLine
              key={key}
              receipt={{
                id: receiptKey(card), kind: card.current as ActionReceiptKind, at: card.currentAt ?? null,
                accountIds: card.currentConnectionIds ?? card.connectionIds, postId: card.postId ?? "",
                undoable: false, target: "plan", settled: true,
              }}
              accounts={accounts}
              onOpen={() => onOpenReceipt(card)}
            />
          );
        }
        const scheduledThen = offersPlacing ? scheduledAt?.get(receiptKey(card)) : undefined;
        if (scheduledThen) {
          // The account(s) the user scheduled from this refusal or offer: its line confirms it.
          return (
            <ActionReceiptLine
              key={key}
              receipt={{
                id: receiptKey(card), kind: "scheduled", at: scheduledThen, accountIds: card.connectionIds,
                postId: card.postId ?? "", undoable: false, target: "plan",
              }}
              accounts={accounts}
              onOpen={() => onOpenReceipt({ ...card, at: scheduledThen })}
            />
          );
        }
        if (card.kind === "failure" && card.code && PACE_CODES.has(card.code)) {
          const reason = card.code === "duplicate_content"
            ? formatMessage({ id: "studio.card.pace_duplicate", defaultMessage: "Same text went out recently" })
            : formatMessage({ id: "studio.card.pace_busy", defaultMessage: "Too close to another post" });
          const networks = placementNetworks(card.connectionIds, accounts);
          return (
            <div key={key} data-testid="action-failure-card" className="flex w-full max-w-[88%] flex-wrap items-center gap-x-3 gap-y-1 py-1">
              <span className="flex min-w-0 items-center gap-2">
                <span aria-hidden className="flex size-3 shrink-0 items-center justify-center"><StatusDot tone="block" /></span>
                <span className="truncate text-[12.5px] text-dim">
                  {[reason, networks || null].filter(Boolean).join(" · ")}
                </span>
              </span>
              {card.nextAllowedAt && card.postId && !cancelled?.has(receiptKey(card)) && (
                <button
                  type="button"
                  disabled={disabled}
                  onClick={() => onScheduleAt(card)}
                  className="shrink-0 text-[11px] text-spot-text hover:underline disabled:opacity-50"
                  suppressHydrationWarning
                >
                  {formatMessage(
                    { id: "studio.card.schedule_at", defaultMessage: "Schedule at {time}" },
                    { time: formatSlotTime(card.nextAllowedAt, intl) },
                  )}
                </button>
              )}
            </div>
          );
        }
        if (card.kind === "publish_offer" && card.offerId && !spentOffers?.has(card.offerId)) {
          return (
            <PublishOfferBlock
              key={key}
              card={card}
              accounts={accounts}
              live={latest && !!onPublishNow}
              publishing={publishingOffer === card.offerId}
              disabled={disabled}
              onConfirm={onPublishNow}
              onScheduleAt={onPublishNow ? onScheduleAt : undefined}
            />
          );
        }
        if (card.kind === "publish_status") {
          const boardGoing = !!goingPosts && [card.sessionPostId, card.postId].some((id) => !!id && goingPosts.has(id));
          return <PublishStatusLine key={key} card={card} accounts={accounts} sessionId={sessionId} boardGoing={boardGoing} onSettled={onPublishSettled} canRetry={!!onPublishNow} disabled={disabled} onReview={() => onOpenReceipt(card)} outcomes={publishOutcomes} />;
        }
        if (card.kind === "failure" && (card.action === "publish_now" || card.reconnect)) {
          return <PublishRefusalLine key={key} card={card} accounts={accounts} />;
        }
        if (card.kind === "reply_offer" && card.offerId && !spentOffers?.has(card.offerId)) {
          return (
            <ReplyOfferCard
              key={key}
              card={card}
              accounts={accounts}
              live={latest && !!replyActions}
              sending={sendingReplyOffer === card.offerId}
              disabled={disabled}
              onSend={replyActions?.send}
              onDismiss={replyActions?.dismiss}
            />
          );
        }
        if (card.kind === "reply_status") {
          const queuedKey = receiptKey({ ...card, scheduledPostIds: (card.replyDeliveries ?? []).flatMap((d) => (d.status === "queued" && d.scheduledPostId ? [d.scheduledPostId] : [])) });
          return (
            <ReplyStatusLine
              key={key}
              card={card}
              disabled={disabled}
              cancelled={cancelled?.has(queuedKey)}
              onCancelQueued={replyActions ? (ids) => replyActions.cancelQueued(card, ids) : undefined}
            />
          );
        }
        if (card.kind === "failure" && card.action === "reply_send") {
          return <ReplyRefusalLine key={key} card={card} />;
        }
        if (card.kind === "media_saved") {
          return <SavedMediaCard key={key} files={card.savedFiles ?? []} />;
        }
        if (card.kind === "connector_approval") {
          return (
            <ConnectorApprovalCard
              key={key}
              card={card}
              live={latest && !!onConnectorDecision}
              disabled={disabled}
              sending={!!card.offerId && decidingConnectorOffer === card.offerId}
              onDecide={onConnectorDecision}
            />
          );
        }
        if (card.kind === "settings_change") {
          return <SettingsChangeCard key={key} card={card} disabled={disabled} onUndo={onUndoSetting} />;
        }
        if (card.kind === "setup_change") {
          return (
            <SetupChangeCard
              key={key}
              card={card}
              accounts={accounts}
              postIds={postIds}
              disabled={disabled}
              onUndo={latest ? onUndoSetup : undefined}
              onShow={onShowSetup}
            />
          );
        }
        if (card.kind === "image" && card.carouselId && card.slide != null) {
          // A carousel's slides are one strip, where its first slide stands.
          const slides = decks.get(card.carouselId) ?? [card];
          if (cards.findIndex((c) => c.kind === "image" && c.carouselId === card.carouselId && c.slide != null) !== index) return null;
          return <CarouselStrip key={key} slides={slides} disabled={disabled} actions={imageActions} />;
        }
        if (card.kind === "image") {
          return <ImageResultCard key={key} card={card} postCount={postCount} disabled={disabled} actions={imageActions} latest={latest} />;
        }
        if (card.kind === "image_offer" && card.prompt) {
          // Only the latest reply's offer can still be generated; a past one reads what it was.
          return <ImageOfferLine key={key} card={card} postIds={postIds} disabled={disabled} actions={latest ? imageOffers : undefined} />;
        }
        if (card.kind === "video_offer" && card.video) {
          // Only the latest reply's offer can be started; any offer follows a click under way. The newest
          // offer of a part of a video in parts stays live: its parts are offered together, pressed one by one.
          return <VideoOfferLine key={key} card={card} postIds={postIds} disabled={disabled} actions={videoActions} live={latest || (!!card.offerId && !!liveSeriesOffers?.has(card.offerId))} />;
        }
        if (card.kind === "video" && card.video) {
          return <VideoResultCard key={key} card={card} disabled={disabled} actions={videoActions} />;
        }
        return null;
      })}
    </div>
  );
}
