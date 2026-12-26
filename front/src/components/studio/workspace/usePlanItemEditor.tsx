"use client";

import { useCallback, useRef, useState } from "react";
import { useIntl } from "react-intl";
import { toast } from "sonner";

import { CreatePostModal } from "@/components/post/CreatePostModal";
import { reportClientError } from "@/lib/reportClientError";
import { listConnectors } from "@/services/connectors";
import { getPost } from "@/services/posts";
import { listScheduledPosts } from "@/services/scheduled-posts";
import type { ConnectorResponse } from "@/types/connector";
import type { Post } from "@/types/post";
import type { ScheduledPost } from "@/types/scheduled-post";

import type { PlanItemView } from "./types";

interface Editing {
  post: Post;
  rows: ScheduledPost[];
  connectors: ConnectorResponse[];
  connectionId?: string;
}

/**
 * A Plan item opened in the composer (the calendar's edit modal): the post, its
 * deliveries and the user's accounts load on click; a save or a schedule change
 * calls `onChanged` so the week reloads. A chat card that went out opens its
 * published post the same way; with no account named, no version is focused.
 * `sessionId` (the chat's) is only the assistant edit log's ref: passing it as
 * the composer's `sessionId` would hide labels and repeat and route save/media
 * through the session.
 */
export function usePlanItemEditor(sessionId: string, onChanged: () => void) {
  const { formatMessage } = useIntl();
  const [editing, setEditing] = useState<Editing | null>(null);
  const [open, setOpen] = useState(false);
  const loading = useRef<string | null>(null);
  // The clicked item while its post loads.
  const [openingId, setOpeningId] = useState<string | null>(null);

  const openItem = useCallback(async (item: Partial<PlanItemView> & Pick<PlanItemView, "id" | "postId">) => {
    if (!item.postId || loading.current) return;
    const postId = item.postId;
    loading.current = postId;
    setOpeningId(item.id);
    try {
      const [post, scheduled, accounts] = await Promise.all([
        getPost(postId),
        listScheduledPosts({ postId }),
        listConnectors(),
      ]);
      setEditing({
        post,
        rows: scheduled.scheduledPosts.filter((row) => row.postId === postId),
        connectors: accounts.connectors,
        connectionId: item.accountId,
      });
      setOpen(true);
    } catch (err) {
      reportClientError("open Plan item in composer", err);
      toast.error(formatMessage({ id: "studio.plan.open_failed", defaultMessage: "Couldn't open that post. Try again." }));
    } finally {
      loading.current = null;
      setOpeningId(null);
    }
  }, [formatMessage]);

  const modal = editing ? (
    <CreatePostModal
      // Studio's Plan tab, not the calendar (the assistant's edit log keeps them apart).
      assistantCaller="studio_modal"
      assistantRefId={sessionId}
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (!next) setEditing(null);
      }}
      connectors={editing.connectors}
      filterConnectionId={editing.post.socialConnectionId || null}
      initialActiveConnectionId={editing.connectionId}
      initialPost={editing.post}
      initialScheduledPosts={editing.rows}
      onPostCreated={onChanged}
      onScheduledChange={onChanged}
    />
  ) : null;

  return { openItem, openingId, modal };
}
