"use client";

import { useState, type ComponentProps } from "react";
import { useIntl } from "react-intl";

import { FreeSlotRow } from "@/components/calendar/FreeSlotRow";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { cn } from "@/lib/utils";
import type { PlanDrag } from "./PlanEntries";
import type { PlanPostEntry, PlanSlotEntry } from "./planItems";
import { accountHandle, type PlanSlotPost, type StudioAccountRef } from "./types";

/** What a free slot's row does. */
export interface PlanSlotActions {
  /** A dragged card dropped on the slot. */
  onMove?: (post: PlanPostEntry, slot: PlanSlotEntry) => void;
  /** The slot picked for a new post: its time and the accounts it is free on. None: the row is not a control. */
  onPickSlot?: (at: string, channelIds: string[]) => void;
  /** The chat's posts with no time: the click offers them beside a new post. */
  slotPosts?: readonly PlanSlotPost[];
  onSchedulePost?: (postId: string, at: string) => void;
  /** The plan's accounts free at that time, whatever the filter shows. */
  freeAt?: (at: string) => ReadonlySet<string>;
  /** A locked calendar: opens the upgrade dialog and answers true. */
  blockWrite?: () => boolean;
}

export function PlanSlotRow({ slot, accounts, avatars, drag, onMove, onPickSlot, slotPosts = [], onSchedulePost, freeAt, blockWrite }: PlanSlotActions & {
  slot: PlanSlotEntry;
  accounts: StudioAccountRef[];
  avatars: boolean;
  drag?: PlanDrag;
}) {
  const dragged = drag?.post ?? null;
  const over = dragged !== null && drag?.overKey === slot.key;
  const row = {
    at: new Date(slot.at),
    accounts: slot.accountIds.flatMap((id) => accounts.find((account) => account.id === id) ?? []),
    avatars,
    className: cn("tap-target", over && "border-spot-text text-spot-text"),
  };
  const pick = onPickSlot && (() => { if (!blockWrite?.()) onPickSlot(slot.at, slot.accountIds); });
  return (
    <div
      className="bg-background px-3 py-1.5"
      data-testid="studio-plan-slot"
      onDragOver={(event) => { if (dragged) { event.preventDefault(); drag?.over(slot.key); } }}
      onDragLeave={() => drag?.leave(slot.key)}
      onDrop={(event) => {
        event.preventDefault();
        if (dragged) onMove?.(dragged, slot);
        drag?.end();
      }}
    >
      {pick && onSchedulePost && slotPosts.length > 0 ? (
        <SlotMenu
          row={row} slot={slot} posts={slotPosts} accounts={accounts} free={freeAt?.(slot.at) ?? new Set(slot.accountIds)}
          blockWrite={blockWrite} onNewPost={() => onPickSlot?.(slot.at, slot.accountIds)} onSchedulePost={onSchedulePost}
        />
      ) : (
        <FreeSlotRow {...row} onPick={pick} />
      )}
    </div>
  );
}

/** The chat has posts with no time: which one the slot is for, or a new one. */
function SlotMenu({ row, slot, posts, accounts, free, blockWrite, onNewPost, onSchedulePost }: {
  row: Parameters<typeof FreeSlotRow>[0];
  slot: PlanSlotEntry;
  posts: readonly PlanSlotPost[];
  accounts: StudioAccountRef[];
  free: ReadonlySet<string>;
  blockWrite?: () => boolean;
  onNewPost: () => void;
  onSchedulePost: (postId: string, at: string) => void;
}) {
  const { formatMessage } = useIntl();
  const [open, setOpen] = useState(false);
  const reason = (post: PlanSlotPost): string | null => {
    if (post.blocked) return post.blocked;
    const taken = post.accountIds.filter((id) => !free.has(id));
    if (taken.length === 0) return null;
    return formatMessage(
      { id: "studio.plan.slot_not_free", defaultMessage: "Not free on {channels}" },
      { channels: taken.map((id) => accountHandle(accounts.find((account) => account.id === id))).filter(Boolean).join(", ") },
    );
  };
  return (
    <DropdownMenu open={open} onOpenChange={(next) => { if (!next || !blockWrite?.()) setOpen(next); }}>
      <DropdownMenuTrigger asChild>
        <SlotMenuButton row={row} />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="max-w-72">
        {posts.map((post) => {
          const why = reason(post);
          return (
            <DropdownMenuItem
              key={post.id}
              disabled={!!why}
              onSelect={() => onSchedulePost(post.id, slot.at)}
              className="flex-col items-start gap-0.5"
            >
              <span>{formatMessage({ id: "studio.plan.slot_schedule_post", defaultMessage: "Schedule post {n} here" }, { n: post.n })}</span>
              {why && <span className="text-xs text-faint">{why}</span>}
            </DropdownMenuItem>
          );
        })}
        <DropdownMenuItem onSelect={onNewPost}>
          {formatMessage({ id: "studio.plan.slot_new_post", defaultMessage: "New post" })}
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/** The menu's trigger is the slot's own button: what the trigger passes goes on it. */
function SlotMenuButton({ row, ...trigger }: { row: Parameters<typeof FreeSlotRow>[0] } & ComponentProps<"button">) {
  return <FreeSlotRow {...row} menu={trigger} />;
}
