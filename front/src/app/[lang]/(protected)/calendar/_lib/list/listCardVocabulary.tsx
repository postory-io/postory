"use client";

import { CardAvatars, type AvatarRow } from "@/components/calendar/cards/CardAvatars";
import { useIntl } from "react-intl";
import { CardLabelDots, CardSourceChip } from "@/components/calendar/cards/CardSource";
import { RepeatNote } from "@/components/calendar/cards/RepeatNote";
import { PostCardStatusStrip } from "@/components/post/PostCardStatusStrip";
import { listCardPhase } from "@/components/post/postCardActions";
import { cardStatusKind, cardStatusTitle, type CardStatusKind } from "@/components/calendar/cards/cardStatus";
import { draftTargetConnectionIds } from "@/components/post/draftTargets";
import { directFailureRows, directPublishingRows, isDirectFailureRow, wentOutBesidesFailures } from "@/components/post/directFailureRows";
import { ClientReviewBadge } from "@/components/review/ClientReviewBadge";
import type { PostCardVocabulary } from "@/components/post/PostCard";
import { useClientNow } from "@/hooks/useClientNow";
import { worstStatus } from "@/lib/calendarGroups";
import { rowShownAt } from "@/lib/calendarTimelineItems";
import { soonestPart } from "@/lib/nextPart";
import { platformRank } from "@/lib/platformNames";
import type { ConnectorResponse } from "@/types/connector";
import type { Post } from "@/types/post";
import type { PostLabel } from "@/types/postLabel";
import type { NextPart, ScheduledPost } from "@/types/scheduled-post";

/** The list's tab a card sits in. */
export type ListTab = "draft" | "scheduled" | "published" | "archived";

/** The accounts a list card posts as, one per account: its deliveries, what went out, or a draft's targets. */
export function listCardAccounts(
  post: Post,
  rows: ScheduledPost[] | undefined,
  connectors: readonly ConnectorResponse[],
): AvatarRow[] {
  const out = new Map<string, AvatarRow>();
  for (const r of rows ?? []) {
    if (out.has(r.socialConnectionId)) continue;
    out.set(r.socialConnectionId, {
      id: r.id,
      socialConnectionId: r.socialConnectionId,
      socialConnectionUsername: r.socialConnectionUsername,
      socialConnectionDisplayName: r.socialConnectionDisplayName ?? null,
      socialConnectionPlatform: r.socialConnectionPlatform,
      socialConnectionAvatarUrl: r.socialConnectionAvatarUrl,
    });
  }
  // A failed Publish now's account (the Failed tab): the account it missed.
  for (const d of post.failedDeliveries ?? []) {
    if (out.has(d.socialConnectionId)) continue;
    out.set(d.socialConnectionId, {
      id: d.id,
      socialConnectionId: d.socialConnectionId,
      socialConnectionUsername: d.username,
      socialConnectionDisplayName: d.displayName ?? null,
      socialConnectionPlatform: d.platform,
      socialConnectionAvatarUrl: d.avatarUrl,
    });
  }
  for (const d of post.publishedDeliveries ?? []) {
    if (out.has(d.socialConnectionId)) continue;
    out.set(d.socialConnectionId, {
      id: d.id,
      socialConnectionId: d.socialConnectionId,
      socialConnectionUsername: d.username,
      socialConnectionDisplayName: d.displayName ?? null,
      socialConnectionPlatform: d.platform,
      socialConnectionAvatarUrl: d.avatarUrl,
    });
  }
  if (out.size === 0) {
    for (const id of draftTargetConnectionIds(post, connectors)) {
      const c = connectors.find((x) => x.id === id);
      if (!c) continue;
      out.set(id, {
        id,
        socialConnectionId: id,
        socialConnectionUsername: c.platform_username,
        socialConnectionDisplayName: c.platform_display_name ?? null,
        socialConnectionPlatform: c.platform,
        socialConnectionAvatarUrl: c.platform_avatar_url,
      });
    }
  }
  // In the calendar card's order: by network, then handle.
  return [...out.values()].sort(
    (a, b) =>
      platformRank(a.socialConnectionPlatform) - platformRank(b.socialConnectionPlatform) ||
      (a.socialConnectionUsername ?? "").localeCompare(b.socialConnectionUsername ?? ""),
  );
}

/**
 * The accounts whose networks a list card's icons show: `listCardAccounts`,
 * or a post on one account with no delivery yet (a draft) by that account.
 */
export function listCardNetworks(
  post: Post,
  accounts: AvatarRow[],
  connectors: readonly ConnectorResponse[],
): AvatarRow[] {
  if (accounts.length > 0) return accounts;
  const own = connectors.find((c) => c.id === post.socialConnectionId);
  if (!own) return [];
  return [{
    id: own.id,
    socialConnectionId: own.id,
    socialConnectionUsername: own.platform_username,
    socialConnectionDisplayName: own.platform_display_name ?? null,
    socialConnectionPlatform: own.platform,
    socialConnectionAvatarUrl: own.platform_avatar_url,
  }];
}

/**
 * A list card's status, as the calendar card's: a post without deliveries
 * reads Draft, or Archived when it is archived (the Archive's posts that never
 * went out), with no time; a post that went out by "Publish now" (no schedule
 * row) Published at that moment; a post with deliveries its worst one's
 * status, at that delivery's time.
 */
export function listCardStatus(
  rows: ScheduledPost[],
  publishedAt: string | null | undefined,
  now: Date | null,
  archived = false,
  platformDeleted = false,
  /** A comment added to a copy that is out, still to go. */
  comment?: NextPart,
): { kind: CardStatusKind; at: Date | null; failureCode?: string | null; nextPart?: NextPart } {
  // A failure a later delivery to its account replaced is history, not the post's status.
  const live = rows.filter((r) => r.status !== "superseded");
  if (live.length > 0 || publishedAt) rows = live;
  // Every copy that went out was deleted from its platform ("Delete from X"): Deleted, as the calendar tile says.
  if (rows.length === 0 && publishedAt) return {
    kind: platformDeleted ? "deleted" : "published", at: new Date(publishedAt), ...(comment && !platformDeleted ? { nextPart: comment } : {}),
  };
  if (rows.length === 0) return { kind: archived ? "archived" : "draft", at: null };
  const status = worstStatus(rows.map((r) => r.status));
  const row = rows.find((r) => r.status === status) ?? rows[0];
  // What went out reads the moment it did, never its plan (as the calendar's card).
  const at = new Date(rowShownAt(row));
  const overdue = !!now && row.mode === "reminder" && row.status === "pending" && at.getTime() < now.getTime();
  return {
    kind: cardStatusKind({ status, mode: row.mode, platformDeleted: row.platformDeleted, tiktokInbox: row.tiktokInbox }, false, overdue), at,
    failureCode: row.failureCode,
    // Part-way out on an account: how far, and when its next part goes.
    ...(status === "publishing" ? { nextPart: soonestPart(rows.map((r) => r.nextPart)) } : {}),
    // Out everywhere, with a comment added to it still to go.
    ...(status === "published" ? { nextPart: comment ?? soonestPart(rows.map((r) => r.nextPart)) } : {}),
  };
}

/** The rows and the moment a card's status reads from, by its tab. */
export function listCardStatusInput(post: Post, rows: ScheduledPost[] | undefined, tab: ListTab) {
  // A draft has no deliveries to read a status from; the Drafts tab is drafts whatever schedule rows it lists.
  // A failed Publish now (the Failed tab's page) reads as a failed delivery.
  // A Publish now still going out reads Publishing on any tab: its post is a draft until a copy is out.
  const going = directPublishingRows(post);
  const capRows = tab === "draft" ? going : [...(rows ?? []), ...directFailureRows(post), ...going];
  // A post that went out by "Publish now" has no schedule row: its copies say when.
  const publishedAt =
    tab === "draft" ? null : (post.publishedDeliveries?.[0]?.publishedAt ?? (tab === "published" ? post.publishedAt : null));
  const copies = tab === "draft" ? [] : (post.publishedDeliveries ?? []);
  return {
    rows: capRows, publishedAt, archived: tab !== "draft" && post.status === "archived",
    platformDeleted: copies.length > 0 && copies.every((d) => d.platformDeleted),
    comment: soonestPart(copies.map((d) => d.nextPart)),
  };
}

/**
 * A list card's client review, by the calendar card's rule:
 * only while the post can still go out — a draft, or a delivery pending or
 * reminded; a published card has no review to act on.
 */
export function listCardReview(post: Post, rows: ScheduledPost[] | undefined) {
  const canGoOut = post.status === "draft" || (rows ?? []).some((r) => r.status === "pending" || r.status === "reminded");
  return canGoOut ? post.clientReview : undefined;
}

/** The series a post starts, off its deliveries (each carries its post's), as the calendar card reads it: a copy the series made has none. */
export function listCardRepeat(rows: ScheduledPost[] | undefined): { interval: string; until: string | null } | null {
  const row = rows?.find((r) => r.repeatInterval);
  return row?.repeatInterval ? { interval: row.repeatInterval, until: row.repeatUntil ?? null } : null;
}

type ListSource = { createdVia: string | null; clientKind: Post["mcpClientKind"] | null; clientLabel: string | null; labels?: PostLabel[] | null };

/**
 * A list card's top line, the post card's status strip: its
 * status as a word (`CardStatusPill`, why on hover), `listCardStatus`'s day and
 * time, a ghost post's mark; then, quiet at the right, who wrote it
 * (`CardSourceChip` muted; nothing for the user's own posts), that it repeats,
 * the labels as dots and a client review. The networks are not repeated here: each account's
 * avatar carries its network badge.
 */
function ListCardTop({
  rows,
  publishedAt,
  archived,
  platformDeleted,
  comment,
  accounts,
  item,
  review,
  ghost,
}: {
  review?: Post["clientReview"];
  rows: ScheduledPost[];
  publishedAt?: string | null;
  archived: boolean;
  platformDeleted: boolean;
  comment?: NextPart;
  accounts: AvatarRow[];
  item: ListSource;
  ghost: boolean;
}) {
  const intl = useIntl();
  const now = useClientNow();
  const { kind, at, failureCode, nextPart } = listCardStatus(rows, publishedAt, now, archived, platformDeleted, comment);
  const statusRow = rows.find((r) => r.status === "failed") ?? rows.find((r) => r.deliveryStage) ?? rows[0];
  const repeat = listCardRepeat(rows);
  const title = cardStatusTitle(
    kind,
    {
      failureCode: failureCode ?? null,
      mediaReason: statusRow?.mediaReason ?? null,
      socialConnectionPlatform: statusRow?.socialConnectionPlatform ?? accounts[0]?.socialConnectionPlatform ?? null,
      status: statusRow?.status ?? kind,
      publishedPartCount: statusRow?.publishedPartCount ?? 0,
      deliveryStage: statusRow?.deliveryStage,
      nextPart,
    },
    intl,
  );
  return (
    <PostCardStatusStrip
      testId="list-card-top"
      timeTestId="list-card-time"
      kind={kind}
      at={at}
      title={title}
      failureCode={failureCode}
      nextPart={nextPart}
      ghost={ghost}
      extras={(
        <>
          <CardSourceChip item={item} muted />
          {repeat && <RepeatNote interval={repeat.interval} until={repeat.until} className="text-[12px]" />}
          <CardLabelDots labels={item.labels ?? []} testId="list-card-labels" className="text-card" />
          <ClientReviewBadge review={review} wordClassName="max-sm:hidden" />
        </>
      )}
    />
  );
}

/**
 * A posts-list card in the calendar card's words (`CalendarPostCard`'s
 * parts): a top line (the source, labels, time, status) and the accounts of a
 * post on several as stacked avatars with their network badges. The card is
 * a preview: a click opens the composer.
 */
export function listCardVocabulary(
  post: Post,
  rows: ScheduledPost[] | undefined,
  connectors: readonly ConnectorResponse[],
  tab: ListTab,
): PostCardVocabulary {
  const accounts = listCardAccounts(post, rows, connectors);
  const source = {
    createdVia: post.createdVia ?? null,
    clientKind: post.mcpClientKind ?? null,
    clientLabel: post.mcpClientLabel ?? null,
    labels: post.labels,
  };
  const status = listCardStatusInput(post, rows, tab);
  const networks = listCardNetworks(post, accounts, connectors);
  // The card's actions read where it stands (`postCardActions`); "overdue" is still scheduled, so no clock.
  // A failed Publish now is its "Didn't reach" strip's to retry, never the schedule's Retry.
  const ownRows = status.rows.filter((r) => !isDirectFailureRow(r));
  const { kind, nextPart } = listCardStatus(ownRows, status.publishedAt, null, status.archived, status.platformDeleted);
  return {
    phase: listCardPhase(kind, wentOutBesidesFailures(post), post.status === "scheduled"),
    partlyOut: kind === "publishing" && !!nextPart,
    canStop: kind === "publishing",
    topStrip: ({ ghost }) => (
      <ListCardTop
        ghost={ghost}
        rows={status.rows}
        publishedAt={status.publishedAt}
        archived={status.archived}
        platformDeleted={status.platformDeleted}
        comment={status.comment}
        accounts={networks}
        item={source}
        review={listCardReview(post, rows)}
      />
    ),
    // One account reads from the card's own avatar; several stack down its avatar column, badges and all.
    avatar: accounts.length > 1 ? <CardAvatars rows={accounts} size={32} max={3} vertical /> : undefined,
  };
}
