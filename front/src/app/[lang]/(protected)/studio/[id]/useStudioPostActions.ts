"use client";

import { useCallback, useRef, type Dispatch, type SetStateAction } from "react";
import { useIntl } from "react-intl";
import { useRouter } from "next/navigation";
import { toast } from "sonner";
import { getSession, deleteSessionPost, restoreSessionPost } from "@/services/sessions";
import { createPostFromSession } from "@/services/posts";
import { ApiError, isLimitError } from "@/services/api";
import { studioMutationError } from "@/lib/studioMutationError";
import { openPostsList } from "@/lib/postsListUrl";
import { canGhost } from "@/types/post";
import { platformName } from "@/components/connectors/processingIssue";
import { usePublishTask } from "@/components/PublishTaskProvider";
import { resolveStudioPublishTarget } from "@/components/chat/studioPublishTarget";
import { accountCharHardLimit } from "@/components/post/sessionPostLimits";
import { showReconnectToast } from "./reconnectToast";
import { isQueued, restoreNotice } from "@/components/chat/restoredAsDraft";
import type { SessionDetail, SessionPostPublishSnapshot } from "@/types/session";
import type { ConnectorResponse } from "@/types/connector";
import { accountLabel } from "@/lib/platformNames";
import { boardSelection, storedSelection, withSelection } from "@/components/chat/boardSelection";

interface StudioPostActionsOptions {
  sessionId: string;
  session: SessionDetail | null;
  setSession: Dispatch<SetStateAction<SessionDetail | null>>;
  connectors: ConnectorResponse[];
}

export function useStudioPostActions({ sessionId, session, setSession, connectors }: StudioPostActionsOptions) {
  const { formatMessage } = useIntl();
  const router = useRouter();
  const { dispatchPublish } = usePublishTask();
  // A second request for an in-flight removal must never reach the server.
  const removingPostIdsRef = useRef<Set<string>>(new Set());
  // Handle post removal (direct API call, no agent message)
  const handleRemovePost = useCallback(async (postId: string) => {
    if (!sessionId) return;
    // Drop duplicate requests for the same post (e.g. rapid double-click).
    if (removingPostIdsRef.current.has(postId)) return;
    removingPostIdsRef.current.add(postId);
    const card = session?.posts.find((p) => p.id === postId);
    try {
      setSession(await deleteSessionPost(sessionId, postId));
      toast.success(isQueued(card)
        ? formatMessage({ id: "post_studio.remove.success_unscheduled", defaultMessage: "Post removed and unscheduled" })
        : formatMessage({ id: "post_studio.remove.success", defaultMessage: "Post removed" }), {
        description: formatMessage({ id: "post_studio.remove.history", defaultMessage: "You can restore it from Post history" }),
        duration: 8000,
        action: {
          label: formatMessage({ id: "post_studio.remove.undo", defaultMessage: "Undo" }),
          onClick: () => {
            void restoreSessionPost(sessionId, postId)
              .then((next) => {
                setSession(next);
                const notice = restoreNotice(next, formatMessage);
                if (notice) toast.info(notice);
              })
              .catch((err) => {
                console.error("Failed to restore post:", err);
                toast.error(studioMutationError(err, formatMessage({ id: "post_studio.remove.restore_failed", defaultMessage: "Could not restore post" }), formatMessage));
              });
          },
        },
      });
    } catch (err) {
      // 404 = post already gone (stale UI / concurrent delete). Treat delete as
      // idempotent: drop the stale card locally instead of surfacing an error.
      if (err instanceof ApiError && err.status === 404) {
        setSession(prev => prev ? {
          ...prev,
          ...withSelection(prev, storedSelection(prev).filter(id => id !== postId)),
          posts: prev.posts.filter(p => p.id !== postId),
        } : prev);
      } else {
        console.error("Failed to remove post:", err);
        toast.error(studioMutationError(err,
          formatMessage({ id: "post_studio.remove.failed", defaultMessage: "Could not remove post" }), formatMessage,
          formatMessage({ id: "post_studio.remove.pending_delivery", defaultMessage: "This post has a scheduled delivery. Cancel it in Calendar, then remove the post." }),
          formatMessage({ id: "post_studio.remove.publishing_now", defaultMessage: "This post is publishing right now. Remove it once that finishes." })));
      }
    } finally {
      removingPostIdsRef.current.delete(postId);
    }
  }, [sessionId, session, setSession, formatMessage]);

  // Remove other posts: every post but the ticked ones.
  const handleRemoveOtherPosts = useCallback(async () => {
    const kept = new Set(boardSelection(session));
    if (!sessionId || !session || kept.size === 0) return;
    const otherPosts = session.posts.filter(p => !kept.has(p.id));
    if (otherPosts.length === 0) return;

    let removedCount = 0;
    let stoppedOnError = false;
    for (const post of otherPosts) {
      try {
        setSession(await deleteSessionPost(sessionId, post.id));
        removedCount += 1;
      } catch (err) {
        if (err instanceof ApiError && err.status === 404) {
          setSession(prev => prev ? {
            ...prev,
            posts: prev.posts.filter(p => p.id !== post.id),
          } : prev);
          continue;
        }
        console.error("Failed to remove other posts:", err);
        toast.error(studioMutationError(err,
          formatMessage({ id: "post_studio.remove.failed", defaultMessage: "Could not remove post" }), formatMessage,
          formatMessage({ id: "post_studio.remove.pending_delivery", defaultMessage: "This post has a scheduled delivery. Cancel it in Calendar, then remove the post." }),
          formatMessage({ id: "post_studio.remove.publishing_now", defaultMessage: "This post is publishing right now. Remove it once that finishes." })));
        stoppedOnError = true;
        break;
      }
    }
    if (removedCount > 0 && !stoppedOnError) toast.success(
      formatMessage({ id: "post_studio.remove.others_removed", defaultMessage: "Other posts removed" }),
      { description: formatMessage({ id: "post_studio.remove.others_history", defaultMessage: "You can restore them from Post history" }) },
    );
  }, [sessionId, session, setSession, formatMessage]);

  // Handle posting to social account (background publish)
  const handlePostToSocial = useCallback(async (postId: string, connectionId: string, expected: SessionPostPublishSnapshot) => {
    if (!session) return;
    // The card flushes inline/thread edits before confirmation. Read the
    // persisted version here so a React state update cannot dispatch old copy.
    const currentSession = await getSession(sessionId);
    const post = currentSession.posts.find((p) => p.id === postId);
    if (!post) {
      setSession(currentSession);
      toast.error(formatMessage({ id: "post_studio.post.no_longer_available", defaultMessage: "This post was removed or replaced. Review your posts before publishing." }));
      return;
    }

    const connector = connectors.find(c => c.id === connectionId);

    if (connector?.token_status && connector.token_status !== "valid") {
      showReconnectToast(
        formatMessage(
          {
            id: "studio.project.reconnect_needed",
            defaultMessage: "Your {platform} channel {username} needs to be reconnected before you can publish.",
          },
          { platform: platformName(connector.platform), username: connector.platform_username ? accountLabel(connector) : "" },
        ),
        formatMessage,
        { platform: connector.platform, authVariant: connector.auth_variant, connectionId: connector.id },
      );
      return;
    }

    const platform = connector?.platform ?? "threads";
    // Resolve per-account settings for the target connection. Fall back to
    // the post's top-level values (which mirror the currently-active account)
    // only if there is no stored entry for this connection.
    const targetSettings = post.perConnectionSettings?.[connectionId];
    const targetTopicTag = targetSettings?.topicTag ?? (post.socialConnectionId === connectionId ? post.topicTag : null);
    const targetCommunityId = targetSettings?.communityId ?? (post.socialConnectionId === connectionId ? post.communityId : null);
    const targetShareWithFollowers = targetSettings?.shareWithFollowers ?? (post.socialConnectionId === connectionId ? (post.shareWithFollowers ?? true) : true);
    // Ghost is Threads-only and single-part: honor it only on a Threads target,
    // and never send thread parts for a ghost publish.
    const targetIsGhost = canGhost(platform) && (targetSettings?.isGhost ?? (post.socialConnectionId === connectionId ? (post.isGhost ?? false) : false));
    const { text: savedText, parts: savedParts, needsReview } = resolveStudioPublishTarget(
      post, connectionId, platform, expected, connector ? accountCharHardLimit(connector) : undefined,
    );
    if (needsReview) {
      setSession(currentSession);
      toast.error(formatMessage({ id: "post_studio.post.review_latest_before_publish", defaultMessage: "This post changed or exceeds the platform limit. Review it before publishing." }));
      return;
    }
    // A saved card IS its saved draft: that draft goes out (its part delays, first
    // comment and per-account claims with it), saved in place first — never the
    // shadow, which left the draft to be published again from Drafts. One gone or
    // already sent is refused there (409), never answered with a copy.
    let publishId = post.dbPostId ?? postId;
    if (post.savedDraftId) {
      try {
        publishId = (await createPostFromSession(sessionId, postId)).post.id;
      } catch (err) {
        if (!isLimitError(err)) toast.error(studioMutationError(err, formatMessage({ id: "post_studio.post.publish_failed", defaultMessage: "Couldn't publish post. Try again." }), formatMessage));
        setSession(await getSession(sessionId).catch(() => currentSession));
        return;
      }
    }
    // Its other accounts stay on the card (their version tabs offer their own Queue).
    const otherAccounts = [post.socialConnectionId, ...Object.entries(post.perConnectionSettings ?? {}).filter(([, s]) => s?.target).map(([id]) => id)]
      .some((id) => !!id && id !== connectionId);
    await dispatchPublish(
      publishId,
      connectionId,
      savedText,
      platform,
      targetTopicTag ?? undefined,
      targetCommunityId ?? undefined,
      targetShareWithFollowers,
      // Once out: a one-account card leaves the board (hard delete, don't archive);
      // one for several accounts re-reads where each stands.
      async () => {
        try {
          setSession(otherAccounts ? await getSession(sessionId) : await deleteSessionPost(sessionId, postId, true));
        } catch {
          // Post already published successfully, removal is best-effort
        }
      },
      "chat",
      savedParts && !targetIsGhost ? savedParts : undefined,
      targetIsGhost,
    );
  }, [session, sessionId, connectors, dispatchPublish, setSession, formatMessage]);

  // Handle adding a post to drafts
  const handleAddToPost = useCallback(async (postId: string) => {
    if (!sessionId) return;
    // A card already saved (it has a placement) is saved again in place, never copied.
    const savedBefore = !!session?.posts.find((p) => p.id === postId)?.placement;
    try {
      await createPostFromSession(sessionId, postId);
      // One draft per board card: a later save updates it. The full detail carries
      // the card's draft (its placement); the save's own session reply is partial.
      setSession(await getSession(sessionId));
      // post_created is fired server-side from POST /posts/from-session.
      toast.success(savedBefore
        ? formatMessage({ id: "studio.project.saved_in_place", defaultMessage: "Saved" })
        : formatMessage({ id: "studio.project.copied_to_drafts", defaultMessage: "Copied to drafts" }), {
        action: {
          label: formatMessage({ id: "studio.project.open_drafts", defaultMessage: "Open drafts" }),
          onClick: () => openPostsList(router.push),
        },
      });
    } catch (err) {
      console.error("Failed to add to posts:", err);
      // Limit hit → global upgrade dialog already shown; skip redundant toast.
      if (!isLimitError(err)) {
        toast.error(studioMutationError(err, formatMessage({ id: "studio.project.add_to_drafts_failed", defaultMessage: "Failed to add to posts" }), formatMessage));
      }
    }
  }, [sessionId, session, setSession, formatMessage, router]);

  // Handle shadow post created for media upload
  const handleShadowCreated = useCallback((postId: string, dbPostId: string) => {
    setSession(prev => prev ? {
      ...prev,
      posts: prev.posts.map(p => (p.id === postId ? { ...p, dbPostId } : p)),
    } : prev);
  }, [setSession]);

  return { handleRemovePost, handleRemoveOtherPosts, handlePostToSocial, handleAddToPost, handleShadowCreated };
}
