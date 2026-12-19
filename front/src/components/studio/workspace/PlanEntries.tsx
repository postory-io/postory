"use client";

import { useState, type DragEvent } from "react";
import { Loader2, MessageSquare } from "lucide-react";
import { useIntl } from "react-intl";

import { CardAvatars } from "@/components/calendar/cards/CardAvatars";
import { CardSourceMark } from "@/components/calendar/cards/CardSource";
import { cardStatusKind, cardStatusTitle } from "@/components/calendar/cards/cardStatus";
import { PostRow } from "@/components/calendar/cards/PostRow";
import { PostRowBox } from "@/components/post/PostsByDateList";
import { Hint } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

import { planMoveBlock, type PlanEntry, type PlanPostEntry } from "./planItems";
import { PlanSlotRow, type PlanSlotActions } from "./PlanSlotRow";
import type { PlanItemView, StudioAccountRef } from "./types";

/** What a Day or a Week does with its entries. */
export interface PlanEntryActions extends PlanSlotActions {
  /** The card dragged now; none: the plan's cards do not move. */
  drag?: PlanDrag;
  /** The posts whose move is on its way, and the one being opened. */
  moving?: ReadonlySet<string>;
  openingId?: string | null;
  onOpenItem?: (item: PlanItemView) => void;
}

export interface PlanEntryListProps extends PlanEntryActions {
  entries: PlanEntry[];
  /** The plan's accounts, then those only its posts' other rows go to. */
  accounts: StudioAccountRef[];
  /** The plan's own accounts. */
  ownIds: ReadonlySet<string>;
  /** The channels shown (empty: all): a group opens on the shown one. */
  channels: readonly string[];
  highlightedId?: string | null;
  /** What an empty day says. */
  empty: string;
}

/**
 * A day's posts and free slots, in time order: the Calendar list's compact rows in
 * its box, the slots the Calendar Day's. A card drags whole onto a free slot of
 * all its channels; one that cannot move says why as the drag starts.
 */
export function PlanEntryList({ entries, accounts, ownIds, channels, highlightedId, empty, drag, moving, openingId, onOpenItem, ...slotActions }: PlanEntryListProps) {
  return (
    <PostRowBox>
      {entries.length === 0 && <p className="bg-background px-3 py-2.5 text-xs text-faint">{empty}</p>}
      {entries.map((entry) => entry.type === "slot" ? (
        <PlanSlotRow key={entry.key} slot={entry} accounts={accounts} avatars={ownIds.size > 1} drag={drag} {...slotActions} />
      ) : (
        <PlanPostRow
          key={entry.key} post={entry} accounts={accounts} ownIds={ownIds} channels={channels} drag={drag} highlightedId={highlightedId}
          moving={!!entry.rows[0].postId && !!moving?.has(entry.rows[0].postId)}
          opening={!!openingId && entry.rows.some((row) => row.id === openingId)}
          onOpenItem={onOpenItem}
        />
      ))}
    </PostRowBox>
  );
}

export interface PlanDrag {
  post: PlanPostEntry | null;
  overKey: string | null;
  /** False: this card does not move (said). */
  start: (post: PlanPostEntry) => boolean;
  over: (key: string) => void;
  leave: (key: string) => void;
  end: () => void;
}

/** The drag under way, shared by every day on screen. `refuse` says why a card does not move. */
export function usePlanDrag(refuse: (post: PlanPostEntry) => boolean): PlanDrag {
  const [post, setPost] = useState<PlanPostEntry | null>(null);
  const [overKey, setOverKey] = useState<string | null>(null);
  return {
    post,
    overKey,
    start: (next) => {
      if (refuse(next)) return false;
      setPost(next);
      return true;
    },
    over: setOverKey,
    leave: (key) => setOverKey((current) => (current === key ? null : current)),
    end: () => { setPost(null); setOverKey(null); },
  };
}

/** The mark of a post this chat wrote (named under the controls while one is on screen). */
export function ThisChatIcon() {
  return <MessageSquare aria-hidden className="size-3.5 shrink-0 text-spot-text" />;
}

function PlanPostRow({ post, accounts, ownIds, channels, highlightedId, moving, opening, drag, onOpenItem }: {
  post: PlanPostEntry;
  accounts: StudioAccountRef[];
  ownIds: ReadonlySet<string>;
  channels: readonly string[];
  highlightedId?: string | null;
  moving: boolean;
  opening: boolean;
  drag?: PlanDrag;
  onOpenItem?: (item: PlanItemView) => void;
}) {
  const intl = useIntl();
  const highlighted = post.rows.find((row) => row.id === highlightedId);
  // On the shown channel, never on one outside the plan.
  const opens = highlighted ?? post.rows.find((row) => channels.includes(row.accountId))
    ?? post.rows.find((row) => ownIds.has(row.accountId)) ?? post.rows[0];
  const status = post.status ?? "pending";
  const { facts } = post;
  const kind = cardStatusKind({ status, mode: facts.mode ?? "auto", platformDeleted: facts.platformDeleted, tiktokInbox: facts.tiktokInbox }, post.kind === "draft", post.overdue);
  const title = cardStatusTitle(kind, {
    status,
    failureCode: facts.failureCode ?? null,
    mediaReason: facts.mediaReason ?? null,
    publishedPartCount: facts.publishedPartCount ?? 0,
    deliveryStage: facts.deliveryStage,
    nextPart: facts.nextPart,
    socialConnectionPlatform: accounts.find((account) => account.id === facts.accountId)?.platform ?? null,
  }, intl);
  const thisChat = intl.formatMessage({ id: "studio.plan.this_chat", defaultMessage: "This chat" });
  const movable = !!drag && !moving && planMoveBlock(post, true) === null;
  const text = post.text?.trim()
    || (post.media?.length
      ? (post.media.some((item) => item.mediaType === "video")
        ? intl.formatMessage({ id: "chat.attach.video", defaultMessage: "Video" })
        : intl.formatMessage({ id: "chat.attach.photo", defaultMessage: "Photo" }))
      : intl.formatMessage({ id: "calendar.card.empty", defaultMessage: "No text" }));
  return (
    <PostRow
      draggable={!!drag && !moving}
      onDragStart={(event: DragEvent) => {
        if (!drag?.start(post)) { event.preventDefault(); return; }
        event.dataTransfer.effectAllowed = "move";
      }}
      onDragEnd={drag?.end}
      data-plan-item={opens.id}
      data-plan-status={post.status ?? undefined}
      aria-busy={opening || moving || undefined}
      onOpen={() => onOpenItem?.(opens)}
      lead={
        <CardAvatars
          size={24}
          max={3}
          rows={post.rows.map((row) => {
            const account = accounts.find((entry) => entry.id === row.accountId);
            return {
              id: row.id,
              socialConnectionId: row.accountId,
              socialConnectionUsername: account?.platform_username ?? null,
              socialConnectionDisplayName: account?.platform_display_name ?? null,
              socialConnectionPlatform: account?.platform ?? null,
              socialConnectionAvatarUrl: account?.platform_avatar_url ?? null,
            };
          })}
        />
      }
      // The panel's room: the slot is as wide as the plan's channels need.
      leadClassName={accounts.length === 1 ? "w-6" : accounts.length === 2 ? "w-11" : undefined}
      source={<CardSourceMark item={facts} size={16} />}
      time={intl.formatTime(new Date(post.at), { hour: "numeric", minute: "2-digit" })}
      phoneTime
      text={text}
      media={post.media}
      marks={post.fromThisChat && (
        <Hint content={thisChat} tapToOpen={false}>
          <span role="img" aria-label={thisChat}><ThisChatIcon /></span>
        </Hint>
      )}
      status={{ kind, title, failureCode: facts.failureCode }}
      end={opening && (
        <Loader2
          role="status"
          aria-label={intl.formatMessage({ id: "studio.plan.opening", defaultMessage: "Opening the post" })}
          className="size-4 shrink-0 animate-spin text-faint"
        />
      )}
      className={cn(
        // Inset: the box clips what sticks out of it.
        highlighted && "shadow-[inset_0_0_0_1.5px_var(--spot-text)]",
        (drag?.post?.key === post.key || moving) && "opacity-50",
        movable && "cursor-grab active:cursor-grabbing",
      )}
    />
  );
}
