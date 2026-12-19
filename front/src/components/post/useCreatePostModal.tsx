"use client";

import { useCallback, useRef, useState } from "react";
import { toast } from "sonner";
import { Loader2 } from "lucide-react";

import { CreatePostModal } from "@/components/post/CreatePostModal";
import { listConnectors } from "@/services/connectors";
import { getPost } from "@/services/posts";
import type { AssistantEditRequest } from "@/services/assistant";
import type { MediaAsset } from "@/services/mediaLibrary";
import { listScheduledPosts } from "@/services/scheduled-posts";
import type { ConnectorResponse } from "@/types/connector";
import type { Post } from "@/types/post";
import type { ScheduledPost } from "@/types/scheduled-post";

import { useDashboardIntl } from "@/components/start/attention/useDashboardIntl";

/**
 * The shared post composer (the start page's New post), in both of its modes.
 *
 * Several surfaces open it (the header button, the empty upcoming/published
 * cards, and an upcoming row for edit), so it lives here rather than in any one
 * of them. Connectors are fetched on the first open, not on mount — the page's
 * whole design is one request at load, and the composer needs the account list
 * only once someone actually opens it.
 *
 * Edit mode mirrors the calendar's `useCalendarPostComposer`: load the post and
 * its own schedule rows, then hand both to the same modal.
 */
export function useCreatePostModal(
  onPostCreated?: () => void,
  /** The edit log's caller tag: Home's own by default; the Media page says `other`. */
  assistantCaller: AssistantEditRequest["caller"] = "home",
  /** Settings → Sets: a blank composer creates a Set (`CreatePostModalProps.setMode`). */
  setMode = false,
): {
  /**
   * Opens a blank composer, or one already scheduled at `presetAt` (an ISO
   * instant) on `connectionId` — Home's "Best times to post" — or one with
   * `libraryAssets` already attached (the Media page's Create post).
   */
  openCreatePost: (presetAt?: string, connectionId?: string, libraryAssets?: MediaAsset[]) => Promise<void>;
  /** Opens the composer in edit mode, focused on `connectionId` when given. */
  openEditPost: (postId: string, connectionId?: string | null) => Promise<void>;
  createPostModal: React.ReactNode;
  isPreparingPost: boolean;
} {
  const t = useDashboardIntl();
  const [open, setOpen] = useState(false);
  const [presetAt, setPresetAt] = useState<string | undefined>(undefined);
  const [presetConnectionId, setPresetConnectionId] = useState<string | null>(null);
  const [presetAssets, setPresetAssets] = useState<MediaAsset[] | undefined>(undefined);
  const [connectors, setConnectors] = useState<ConnectorResponse[] | null>(null);
  const [isPreparingPost, setIsPreparingPost] = useState(false);
  const pendingRef = useRef<Promise<ConnectorResponse[]> | null>(null);

  const [editOpen, setEditOpen] = useState(false);
  const [editPost, setEditPost] = useState<Post | null>(null);
  const [editRows, setEditRows] = useState<ScheduledPost[]>([]);
  const [editConnectionId, setEditConnectionId] = useState<string | null>(null);
  const [isLoadingEdit, setIsLoadingEdit] = useState(false);

  /** The connector list, fetched once and cached for both modes. */
  const ensureConnectors = useCallback((): Promise<ConnectorResponse[]> => {
    if (connectors) return Promise.resolve(connectors);
    if (pendingRef.current) return pendingRef.current;
    const request = listConnectors()
      .then((response) => {
        setConnectors(response.connectors);
        return response.connectors;
      })
      .finally(() => {
        pendingRef.current = null;
      });
    pendingRef.current = request;
    return request;
  }, [connectors]);

  const composerError = useCallback(() => {
    toast.error(
      t("composer.error", "Couldn’t prepare the post composer. Please try again."),
    );
  }, [t]);

  const openCreatePost = useCallback((at?: string, connectionId?: string, libraryAssets?: MediaAsset[]): Promise<void> => {
    setPresetAt(at);
    setPresetConnectionId(connectionId ?? null);
    setPresetAssets(libraryAssets?.length ? libraryAssets : undefined);
    setOpen(true);
    if (connectors) return Promise.resolve();
    setIsPreparingPost(true);
    return ensureConnectors()
      .then(() => undefined)
      .catch((error) => {
        setOpen(false);
        composerError();
        throw error;
      })
      .finally(() => setIsPreparingPost(false));
  }, [connectors, ensureConnectors, composerError]);

  const openEditPost = useCallback(
    async (postId: string, connectionId?: string | null): Promise<void> => {
      setIsLoadingEdit(true);
      try {
        const [loadedConnectors, post, siblings] = await Promise.all([
          ensureConnectors(),
          getPost(postId),
          // Server-side filter to this post's rows: a global fetch is capped
          // and ordered by time, so a heavy user's rows could fall outside it.
          listScheduledPosts({ postId }),
        ]);
        if (loadedConnectors.length === 0) throw new Error("no connectors");
        setEditPost(post);
        setEditRows(siblings.scheduledPosts.filter((sp) => sp.postId === postId));
        setEditConnectionId(connectionId ?? null);
        setEditOpen(true);
      } catch (error) {
        composerError();
        throw error;
      } finally {
        setIsLoadingEdit(false);
      }
    },
    [ensureConnectors, composerError],
  );

  const closeEdit = useCallback((next: boolean) => {
    setEditOpen(next);
    if (!next) {
      setEditPost(null);
      setEditRows([]);
      setEditConnectionId(null);
    }
  }, []);

  const createPostModal = (
    <>
      {isLoadingEdit && (
        <div className="fixed inset-0 z-40 flex items-center justify-center bg-background/60">
          <Loader2 className="size-6 animate-spin text-muted-foreground" />
        </div>
      )}

      {open && connectors && (
        <CreatePostModal
          assistantCaller={assistantCaller}
          open={open}
          onOpenChange={setOpen}
          connectors={connectors}
          filterConnectionId={presetConnectionId}
          initialScheduledAt={presetAt}
          initialLibraryAssets={presetAssets}
          onPostCreated={() => {
            setOpen(false);
            onPostCreated?.();
          }}
          setMode={setMode}
          onOpenPost={setMode ? undefined : (postId) => { void openEditPost(postId).catch(() => undefined); }}
        />
      )}

      {editPost && connectors && (
        <CreatePostModal
          assistantCaller={assistantCaller}
          open={editOpen}
          onOpenChange={closeEdit}
          connectors={connectors}
          filterConnectionId={editPost.socialConnectionId}
          initialActiveConnectionId={editConnectionId ?? undefined}
          initialPost={editPost}
          initialScheduledPosts={editRows}
          onPostCreated={() => onPostCreated?.()}
          onScheduledChange={() => onPostCreated?.()}
        />
      )}
    </>
  );

  return { openCreatePost, openEditPost, createPostModal, isPreparingPost };
}
