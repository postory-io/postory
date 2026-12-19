"use client";

import { useCallback, useMemo, useState } from "react";
import { useIntl } from "react-intl";

import { requestCardSchedule } from "@/components/post/cardFocus";
import { CreatePostModal } from "@/components/post/CreatePostModal";
import type { PlanSlotPost } from "@/components/studio/workspace/types";
import type { ConnectorResponse } from "@/types/connector";
import type { SessionDetail } from "@/types/session";

import { placingAccountIds } from "./useStudioWorkPanel";

export interface PlanSlotsOptions {
  sessionId: string;
  session: SessionDetail | null;
  connectors: ConnectorResponse[];
  /** The chat's "Write for": a post with no channel of its own takes the first. */
  chatAccountIds: readonly string[];
  isProcessing: boolean;
  /** A board card brought on screen (`useStudioWorkPanel.showPost`). */
  showPost: (postId: string, open: boolean) => void;
  /** A post was made or scheduled: the plan and the chat read it. */
  onChanged: () => void;
}

/**
 * What a free slot of the Plan starts: the composer on a new post at that time on
 * exactly the slot's channels, or a post of the chat with no time yet in its card's
 * own composer. Nothing is scheduled before its button there.
 */
export function usePlanSlots({ sessionId, session, connectors, chatAccountIds, isProcessing, showPost, onChanged }: PlanSlotsOptions) {
  const { formatMessage } = useIntl();
  const [slot, setSlot] = useState<{ at: string; channelIds: string[] } | null>(null);
  const [open, setOpen] = useState(false);

  const pickSlot = useCallback((at: string, channelIds: string[]) => {
    setSlot({ at, channelIds });
    setOpen(true);
  }, []);

  const schedulePost = useCallback((postId: string, at: string) => {
    showPost(postId, true);
    // The card is on screen by then (as `focusSetup`).
    window.setTimeout(() => requestCardSchedule({ postId, at }), 400);
  }, [showPost]);

  const posts = session?.posts;
  const slotPosts = useMemo((): PlanSlotPost[] => (posts ?? []).flatMap((post, i) => {
    const placement = post.placement;
    if (placement && (placement.state !== "draft_saved" || placement.at || Object.keys(placement.sent ?? {}).length > 0)) return [];
    const accountIds = placingAccountIds(post, undefined, chatAccountIds);
    const blocked = isProcessing
      ? formatMessage({ id: "chat.attach.wait_for_agent", defaultMessage: "Available when the agent finishes" })
      : accountIds.length === 0
        ? formatMessage({ id: "studio.work.pick_account", defaultMessage: "Pick a channel" })
        : accountIds.some((id) => !connectors.some((connector) => connector.id === id))
          ? formatMessage({ id: "studio.plan.slot_disconnected", defaultMessage: "One of its channels is no longer connected" })
          : null;
    return [{ id: post.id, n: i + 1, accountIds, blocked }];
  }), [posts, chatAccountIds, isProcessing, connectors, formatMessage]);

  const modal = slot && (
    <CreatePostModal
      assistantCaller="studio_modal"
      assistantRefId={sessionId}
      open={open}
      onOpenChange={setOpen}
      connectors={connectors}
      filterConnectionId={null}
      initialConnectionIds={slot.channelIds}
      initialScheduledAt={slot.at}
      onPostCreated={onChanged}
      onScheduledChange={onChanged}
    />
  );

  return { pickSlot, schedulePost, slotPosts, modal };
}
