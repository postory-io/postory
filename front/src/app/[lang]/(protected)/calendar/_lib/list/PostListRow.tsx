"use client";

import { useRef, useState } from "react";
import { useIntl } from "react-intl";

import { CardAvatars } from "@/components/calendar/cards/CardAvatars";
import { CardSourceMark } from "@/components/calendar/cards/CardSource";
import { PostRow } from "@/components/calendar/cards/PostRow";
import { cardStatusTitle } from "@/components/calendar/cards/cardStatus";
import { AutoPlugChip } from "@/components/post/AutoPlugChip";
import { PostCardDialogs } from "@/components/post/PostCardDialogs";
import { ClientReviewBadge } from "@/components/review/ClientReviewBadge";
import { PostCardListMenu } from "@/components/post/PostCardMenu";
import { listCardPhase, postCardActions } from "@/components/post/postCardActions";
import { usePostCardAccount, usePostCardActions } from "@/components/post/usePostCardActions";
import { cardMediaRows } from "@/components/post/scheduleRowInsight";
import { wentOutBesidesFailures } from "@/components/post/directFailureRows";
import { useClientNow } from "@/hooks/useClientNow";
import { frozenCardMedia } from "@/lib/approvedDelivery";
import type { ConnectorResponse } from "@/types/connector";
import type { PartInput, Post, PostStatus } from "@/types/post";
import type { ScheduledPost } from "@/types/scheduled-post";

import { listCardAccounts, listCardNetworks, listCardReview, listCardStatus, listCardStatusInput, type ListTab } from "./listCardVocabulary";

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
 * the card's own (`PostCardListMenu`, Open in editor,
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
  const text = post.content.trim() || intl.formatMessage({ id: "calendar.card.empty", defaultMessage: "No text" });
  // A frozen delivery's approved attachments in their approved order (one that went out too), else the draft's.
  const live = cardMediaRows(rows ?? []);
  const liveAccounts = new Set(live.map((r) => r.socialConnectionId));
  const frozen = liveAccounts.size === 1 ? frozenCardMedia(live, live[0].socialConnectionId) : null;
  const media = (frozen ?? post.media)
    .filter((m) => m.status === "uploaded")
    .map((m) => ({ url: m.publicUrl, mediaType: m.mediaType, ...(m.mediaType === "audio" && { name: m.fileName }) }));
  const actions = useListRowActions(post, currentStatus, rows, connectors, onPostChange);
  // The newest delivery's Auto-plug, while it watches or once it ended (a canceled one says nothing).
  const plugRun = post.autoPlugRuns?.find((run) => run.status !== "canceled" && !run.deleted);
  // The card's dialogs mount with the row's first one opened (a day of rows mounts none), then stay for their close.
  const anyOpen = actions.isScheduleOpen || actions.showArchiveWarning || actions.cancelSchedule.impact !== null
    || actions.showDeleteWarning || actions.showPostWarning || actions.isCustomizeDrawerOpen || !!actions.confirmConnector;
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
        lead={<CardAvatars rows={accounts} size={24} max={3} />}
        source={<CardSourceMark item={source} size={16} />}
        // A draft has no time: no "—" in its place; the Drafts tab keeps no slot for one.
        time={time || tab !== "draft" ? time : undefined}
        fullTime={fullTime}
        text={text}
        media={media}
        marks={plugRun && <AutoPlugChip run={plugRun} className="max-w-[40%] shrink-0 max-sm:hidden" />}
        badge={<ClientReviewBadge review={listCardReview(post, rows)} wordClassName="max-sm:hidden" />}
        status={{ kind, failureCode, title: statusTitle }}
        end={
          <span className="flex shrink-0 items-center" onClick={stop} onKeyDown={stop}>
            <PostCardListMenu post={post} order={model.menu} actions={actions} />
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
          xLinkBlockOpen={false}
          setXLinkBlockOpen={NOOP}
        />
      </span>}
    </>
  );
}

const NOOP = () => {};
const DONE = async () => true;

/**
 * `PostCard`'s post-level actions for a row: the status moves, delete and the
 * editor, with their confirmations. A row edits nothing in place, so the
 * card's inline-editing inputs (its text, thread, settings) are its saved
 * post's, and the account and publish actions are never offered here.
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
  const [, setIsSaving] = useState(false);
  return usePostCardActions({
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
    settingsMap: {},
    seedConnection: NOOP,
    mergeSettingsFromServer: NOOP,
    setIsSaving,
    setXLinkBlockOpen: NOOP,
    saveThread: DONE,
    flushBody: DONE,
    pendingPartsRef,
  });
}
