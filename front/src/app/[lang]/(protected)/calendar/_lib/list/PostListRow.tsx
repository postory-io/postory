"use client";

import { useRef, useState } from "react";
import { useIntl } from "react-intl";

import { CardAvatars } from "@/components/calendar/cards/CardAvatars";
import { CardSourceMark } from "@/components/calendar/cards/CardSource";
import { PostRow } from "@/components/calendar/cards/PostRow";
import { RepeatNote } from "@/components/calendar/cards/RepeatNote";
import { cardStatusTitle, type CardStatusKind } from "@/components/calendar/cards/cardStatus";
import { AutoPlugChip } from "@/components/post/AutoPlugChip";
import { PostCardDialogs } from "@/components/post/PostCardDialogs";
import { ClientReviewBadge } from "@/components/review/ClientReviewBadge";
import { PostCardListMenu } from "@/components/post/PostCardMenu";
import { listCardPhase, postCardActions } from "@/components/post/postCardActions";
import { usePostCardAccount, usePostCardActions } from "@/components/post/usePostCardActions";
import { usePostCardSettings } from "@/components/post/usePostCardSettings";
import { useXLinkPriceAcknowledgement } from "@/components/post/useXLinkPriceAcknowledgement";
import { draftTargetConnectionIds } from "@/components/post/draftTargets";
import { usePublishTask } from "@/components/PublishTaskProvider";
import { containsLink } from "@/lib/xLinks";
import { cardMediaRows, guardFirstPartFor, liveDeliveryRows } from "@/components/post/scheduleRowInsight";
import { wentOutBesidesFailures } from "@/components/post/directFailureRows";
import { useClientNow } from "@/hooks/useClientNow";
import { frozenCardMedia } from "@/lib/approvedDelivery";
import type { ConnectorResponse } from "@/types/connector";
import type { PartInput, Post, PostStatus } from "@/types/post";
import type { ScheduledPost } from "@/types/scheduled-post";

import { listCardAccounts, listCardNetworks, listCardRepeat, listCardReview, listCardStatus, listCardStatusInput, type ListTab } from "./listCardVocabulary";

/** Events from the row's menus and dialogs (portalled, but bubbling through React) never open the row. */
const stop = (e: { stopPropagation: () => void }) => e.stopPropagation();

interface PostListRowProps {
  post: Post;
  /** The tab whose words the status takes (All: the post's own). */
  tab: ListTab;
  /** The status the card's actions act from (`PostCard`'s `currentStatus`). */
  currentStatus: PostStatus;
  rows: ScheduledPost[] | undefined;
  connectors: ConnectorResponse[];
  onPostChange: () => void;
}

/**
 * The posts list's Compact density: one line per post, in the calendar's
 * Month-row look (`CalendarPostCard` `row`) — its accounts' avatars, its source's
 * mark, the time, one line of its copy, its first media and its status icon
 * (the word on hover) — so a whole day scans at a glance. A click (or Enter)
 * opens the post in the editor, as a card's Open in editor does; its "⋯" is
 * the card's own (`PostCardListMenu`, Open in editor, Publish now,
 * Duplicate, a sent post's Stats and Delete from, Move to Drafts, Move to
 * Archive, Back to Draft, Delete permanently, through `usePostCardActions` and
 * its dialogs) — one menu per row.
 */
export function PostListRow({ post, tab, currentStatus, rows, connectors, onPostChange }: PostListRowProps) {
  const intl = useIntl();
  const now = useClientNow();
  const statusInput = listCardStatusInput(post, rows, tab);
  const { kind, at, failureCode, nextPart } = listCardStatus(statusInput.rows, statusInput.publishedAt, now, statusInput.archived, statusInput.platformDeleted);
  const statusRow = statusInput.rows.find((r) => r.status === "failed") ?? statusInput.rows.find((r) => r.deliveryStage) ?? statusInput.rows[0];
  const statusTitle = cardStatusTitle(
    kind,
    {
      failureCode: failureCode ?? null,
      mediaReason: statusRow?.mediaReason ?? null,
      socialConnectionPlatform: statusRow?.socialConnectionPlatform ?? post.socialConnectionPlatform ?? null,
      status: statusRow?.status ?? kind,
      publishedPartCount: statusRow?.publishedPartCount ?? 0,
      deliveryStage: statusRow?.deliveryStage,
      nextPart,
    },
    intl,
  );
  const source = { createdVia: post.createdVia ?? null, clientKind: post.mcpClientKind ?? null, clientLabel: post.mcpClientLabel ?? null };
  const accounts = listCardNetworks(post, listCardAccounts(post, rows, connectors), connectors);
  const time = at ? intl.formatTime(at, { hour: "numeric", minute: "2-digit" }) : null;
  const fullTime = at ? intl.formatDate(at, { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) : null;
  const repeat = listCardRepeat(statusInput.rows);
  const text = post.content.trim() || intl.formatMessage({ id: "calendar.card.empty", defaultMessage: "No text" });
  // A frozen delivery's approved attachments in their approved order (one that went out too), else the draft's.
  const live = cardMediaRows(rows ?? []);
  const liveAccounts = new Set(live.map((r) => r.socialConnectionId));
  const frozen = liveAccounts.size === 1 ? frozenCardMedia(live, live[0].socialConnectionId) : null;
  const media = (frozen ?? post.media)
    .filter((m) => m.status === "uploaded")
    .map((m) => ({ url: m.publicUrl, mediaType: m.mediaType, ...(m.mediaType === "audio" && { name: m.fileName }) }));
  const { actions, publishNow, rootTextFor, xLinkPrice, xLinkBlockOpen, setXLinkBlockOpen } = useListRowActions(post, currentStatus, rows, connectors, onPostChange);
  // The newest delivery's Auto-plug, while it watches or once it ended (a canceled one says nothing).
  const plugRun = post.autoPlugRuns?.find((run) => run.status !== "canceled" && !run.deleted);
  // The card's dialogs mount with the row's first one opened (a day of rows mounts none), then stay for their close.
  const anyOpen = actions.isScheduleOpen || actions.showArchiveWarning || actions.cancelSchedule.impact !== null
    || actions.showDeleteWarning || actions.showPostWarning || actions.isCustomizeDrawerOpen || !!actions.confirmConnector
    || actions.reviewConfirmActive || xLinkBlockOpen;
  const [dialogsMounted, setDialogsMounted] = useState(false);
  if (anyOpen && !dialogsMounted) setDialogsMounted(true);
  const open = () => actions.setIsScheduleOpen(true);
  // A post that went out never goes back to Drafts (`PostCardHeaderActions`' rule).
  const wentOut = wentOutBesidesFailures(post);
  const isArchived = currentStatus === "archived";

  // The card's own "⋯": the same rows, in the same order, as the Cards view's.
  const model = postCardActions({ surface: "compact", phase: listCardPhase(kind, wentOut, currentStatus === "scheduled"), archived: isArchived });

  return (
    <>
      <PostRow
        data-testid="post-list-row"
        data-post-id={post.id}
        onOpen={open}
        // On a narrow phone three accounts and more are one and "+N", closer together: with a time and a repeat
        // they left the copy no room (320-390px).
        className="max-[400px]:gap-1.5"
        lead={accounts.length > 2 ? (
          <>
            <CardAvatars rows={accounts} size={24} max={3} className="max-[400px]:hidden" />
            <CardAvatars rows={accounts} size={24} max={1} className="min-[401px]:hidden" />
          </>
        ) : <CardAvatars rows={accounts} size={24} max={3} />}
        // On a phone only as wide as its accounts: the empty rest of the slot is the copy's room.
        leadClassName="w-[4.75rem] max-sm:w-auto"
        source={<CardSourceMark item={source} size={16} />}
        // A draft has no time: no "—" in its place; the Drafts tab keeps no slot for one.
        time={time || tab !== "draft" ? time : undefined}
        fullTime={fullTime}
        // On a phone the time shows only while the post is still to go out.
        phoneTime={STILL_TO_GO.has(kind) && "fit"}
        text={text}
        media={media}
        marks={(
          <>
            {plugRun && <AutoPlugChip run={plugRun} className="max-w-[40%] shrink-0 max-sm:hidden" />}
            {repeat && <RepeatNote interval={repeat.interval} until={repeat.until} iconOnly />}
          </>
        )}
        badge={<ClientReviewBadge review={listCardReview(post, rows)} wordClassName="max-sm:hidden" />}
        status={{ kind, failureCode, title: statusTitle }}
        end={
          <span className="flex shrink-0 items-center" onClick={stop} onKeyDown={stop}>
            <PostCardListMenu post={post} order={model.menu} actions={actions} publishNow={publishNow} />
          </span>
        }
      />
      {/* Outside the row: a click in a dialog must not reach the row's open. */}
      {dialogsMounted && <span className="contents" onClick={stop} onKeyDown={stop}>
        <PostCardDialogs
          assistantCaller={currentStatus === "draft" || isArchived ? "drafts_modal" : "calendar"}
          post={post}
          connectors={connectors}
          scheduledPosts={rows}
          effectiveConnectionId={post.socialConnectionId}
          onPostChange={onPostChange}
          actions={actions}
          rootTextFor={rootTextFor}
          xLinkPrice={xLinkPrice}
          xLinkBlockOpen={xLinkBlockOpen}
          setXLinkBlockOpen={setXLinkBlockOpen}
          onMoveLinkToReply={() => {
            setXLinkBlockOpen(false);
            actions.openComposerAt("move_link");
          }}
        />
      </span>}
    </>
  );
}

const STILL_TO_GO: ReadonlySet<CardStatusKind> = new Set(["scheduled", "reminder", "overdue"]);
const NOOP = () => {};
const DONE = async () => true;

/**
 * `PostCard`'s post-level actions for a row: Publish now, the status moves,
 * delete and the editor, with their confirmations. A row edits nothing in
 * place, so the card's inline-editing inputs (its text, thread, settings) are
 * its saved post's, and the account switch is never offered here.
 */
function useListRowActions(
  post: Post,
  currentStatus: PostStatus,
  rows: ScheduledPost[] | undefined,
  connectors: ConnectorResponse[],
  onPostChange: () => void,
) {
  const { account, setAccount } = usePostCardAccount(post);
  const pendingPartsRef = useRef<PartInput[] | null>(null);
  // Where the post goes, as `PostCard` reads it: what is queued or on its way, else its accounts.
  const { activeConnectionIdsByPost } = usePublishTask();
  const sending = [...(activeConnectionIdsByPost[post.id] ?? []), ...(post.publishingConnectionIds ?? [])];
  const queued = [...new Set([...liveDeliveryRows(rows ?? []).map((r) => r.socialConnectionId), ...sending])];
  const targets = queued.length > 0 ? queued
    : post.deliveredConnectionIds?.length ? post.deliveredConnectionIds : draftTargetConnectionIds(post, connectors);
  const accountIds = targets.length > 0 ? targets : account.id ? [account.id] : [];
  const settings = usePostCardSettings({ source: post, effectiveConnectionId: null, save: null });
  // The X link fee of the account being published to is asked about first, as on the card.
  const [xLinkBlockOpen, setXLinkBlockOpen] = useState(false);
  const confirmConnectorState = useState<ConnectorResponse | null>(null);
  const target = confirmConnectorState[0];
  const rootTextFor = (id: string) =>
    guardFirstPartFor({ post, targetConnectionId: id, cardEditsConnectionId: null, onScreenFirstPart: post.content });
  const xLinkPrice = useXLinkPriceAcknowledgement({
    enabled: true, proactive: false, loadPrice: xLinkBlockOpen,
    eligibleIds: target?.platform === "x" && !post.replyTo && containsLink(rootTextFor(target.id)) ? [target.id] : [],
    targetCount: 1,
    setOpen: setXLinkBlockOpen,
  });
  const actions = usePostCardActions({
    post,
    currentStatus,
    onPostChange,
    connectors,
    scheduledPosts: rows,
    displayPlatform: post.socialConnectionPlatform ?? null,
    editedContent: post.content,
    showThreadBody: post.isThread,
    hasDeliveryContext: (rows?.length ?? 0) > 0,
    singleDeliveryConnectionId: null,
    account,
    setAccount,
    settingsMap: settings.settingsMap,
    seedConnection: NOOP,
    mergeSettingsFromServer: NOOP,
    setIsSaving: NOOP,
    setXLinkBlockOpen,
    xLinkNeedsAcknowledgement: xLinkPrice.needsAcknowledgement,
    saveThread: DONE,
    flushBody: DONE,
    pendingPartsRef,
    confirmConnectorState,
  });
  const canPublish = connectors.length > 0 && sending.length === 0 && (!!post.content.trim() || post.media.length > 0);
  return {
    actions, rootTextFor, xLinkPrice, xLinkBlockOpen, setXLinkBlockOpen,
    publishNow: canPublish ? () => actions.publishNow(accountIds) : undefined,
  };
}
