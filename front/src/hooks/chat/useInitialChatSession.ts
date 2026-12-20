"use client";

import { useEffect, useRef, useState, useSyncExternalStore, type Dispatch, type RefObject, type SetStateAction } from "react";
import { useRouter } from "next/navigation";
import { useIntl } from "react-intl";
import analytics from "@/lib/analytics";

import type { PendingMessage } from "@/components/chat/MessageList";
import { imageDefaults } from "@/components/media/aiImageMemory";
import { getTaskStatus, type TaskStatus } from "@/services/sessions";
import type { SendMessageRequest, SessionDetail } from "@/types/session";
import type { StudioSurface } from "@/types/studio";

import { SURFACE_BASE_PATH, appendErrorMessage, errorMessageOf, httpStatusOf, turnFailureLine } from "./chatSessionErrors";
import type { ChatSendOptions } from "./chatSessionTypes";
import { bubbleSlugs, hasPendingTurn, takePendingTurn } from "./pendingTurn";
import { newClientTurnId, turnPhotoFields, type SentTurn } from "./turnActivity";

type Setter<T> = Dispatch<SetStateAction<T>>;
/** A poll waiting only for a rescue to finish writing its closing line. */
export const CLOSING_ONLY = "closing";

interface InitialChatSessionOptions {
  sessionId: string;
  expectedSurface: StudioSurface;
  fetchSession: () => Promise<SessionDetail | null>;
  setSession: Setter<SessionDetail | null>;
  setPendingMessage: Setter<PendingMessage | null>;
  setIsSending: Setter<boolean>;
  lastSendOptionsRef: RefObject<ChatSendOptions | null>;
  closingRef: RefObject<boolean>;
  dispatchSend: (turn: SentTurn, request: SendMessageRequest, initial: boolean) => Promise<unknown>;
  startTaskPolling: (taskId: string) => void;
  /** A viewer who may open another user's chat read-only (`edition/foreignAccess`): the task read waits for
   *  the detail and goes only for a chat of theirs — another's task read is owner-only and 404s. */
  viewerOpensOthers?: boolean;
}

/** sessionStorage has no change event within a tab; the hook re-reads on its own renders. */
const noSubscription = () => () => {};

/** A rejected speculative GET is observed immediately, even while detail is still loading. */
function readTaskStatus(sessionId: string) {
  return getTaskStatus(sessionId).then(
    status => ({ ok: true as const, status }),
    error => ({ ok: false as const, error }),
  );
}

/**
 * Load a transcript independently of task discovery. Its content can paint while
 * the task GET waits, but a send stays gated until reconnect has been resolved.
 * Pending first turns keep their original detail -> surface check -> single send.
 */
export function useInitialChatSession(options: InitialChatSessionOptions) {
  const { sessionId, fetchSession } = options;
  const router = useRouter();
  const intl = useIntl();
  const intlRef = useRef(intl);
  useEffect(() => { intlRef.current = intl; }, [intl]);
  const [isLoading, setIsLoading] = useState(true);
  const [notFound, setNotFound] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // This load carries a page's first turn (a new chat): its host may say so on
  // the loader. An external-store read, not a render-time one: the server
  // snapshot is false, so a hard load hydrates without a mismatch (React #418),
  // and a client navigation reads it on its first render, so the generic line
  // never flashes before it.
  const isStartingTurn = useSyncExternalStore(
    noSubscription,
    () => Boolean(sessionId) && hasPendingTurn(sessionId),
    () => false,
  );
  const latest = useRef(options);
  useEffect(() => { latest.current = options; }, [options]);
  // A token belongs to one effect, so an old completion cannot unlock a new load.
  const reconnectGateRef = useRef<object | null>({});

  useEffect(() => {
    let cancelled = false;
    const token = {};
    reconnectGateRef.current = token;
    const releaseGate = () => {
      if (reconnectGateRef.current === token) reconnectGateRef.current = null;
    };

    async function initialFetch() {
      try {
        setIsLoading(true);
        setError(null);
        setNotFound(false);
        const statusRead = sessionId && !hasPendingTurn(sessionId) && !latest.current.viewerOpensOthers
          ? readTaskStatus(sessionId) : null;
        const data = await fetchSession();
        if (cancelled) return;
        if (!data) {
          setNotFound(true);
          return;
        }

        const surface = data.surface ?? "posts";
        if (surface !== latest.current.expectedSurface) {
          const basePath = SURFACE_BASE_PATH[surface];
          if (basePath) router.replace(`${basePath}/${sessionId}`);
          else setNotFound(true);
          return;
        }
        latest.current.setSession(data);

        // The page's first turn: its text, its photos, or both, with the start
        // composer's image settings (S5b; else the remembered ones).
        const pending = takePendingTurn(sessionId);
        if (pending.content || pending.photos.length) {
          const photos = pending.photos.length ? pending.photos : undefined;
          const turn: SentTurn = { content: pending.content ?? "", clientTurnId: newClientTurnId() };
          latest.current.setPendingMessage({
            content: turn.content, timestamp: new Date().toISOString(), clientTurnId: turn.clientTurnId, photos, attachedPosts: pending.posts,
            ...(pending.capture ? { capture: pending.capture } : {}),
            ...bubbleSlugs(pending.slugs),
          });
          const defaults = pending.imageDefaults ?? imageDefaults();
          const image = pending.imageTurn ? { intent: "generate_image" as const, image: pending.imageTurn } : {};
          // Its video inputs: the photos' roles and the message's reference videos and audio.
          const video = pending.videoDefaults ? { videoDefaults: pending.videoDefaults } : {};
          latest.current.lastSendOptionsRef.current = { message: turn.content, model: null, photos, attachedPosts: pending.posts, ...(defaults ? { imageDefaults: defaults } : {}),
            ...(pending.slugs ? { slugs: pending.slugs } : {}), ...image, ...video };
          latest.current.setIsSending(true);
          setIsLoading(false);
          await latest.current.dispatchSend(turn, { message: turn.content, ...turnPhotoFields(turn, photos, pending.posts), imageDefaults: defaults, ...image, ...video }, true);
          return;
        }

        setIsLoading(false);
        // Another user's chat (a read-only view): its turns are the owner's, never polled here.
        if (data.isOwner === false) return;
        try {
          const outcome = await (statusRead || readTaskStatus(sessionId));
          if (cancelled) return;
          if (!outcome.ok) throw outcome.error;
          const taskStatus: TaskStatus = outcome.status;
          if (taskStatus.status === "processing" && taskStatus.taskId) {
            latest.current.startTaskPolling(taskStatus.taskId);
          } else if (taskStatus.rescuePending) {
            latest.current.closingRef.current = true;
            latest.current.startTaskPolling(CLOSING_ONLY);
          } else if (taskStatus.status === "completed" || taskStatus.rescued) {
            // The parallel detail GET may precede a closing line. Read AFTER
            // terminal status, as the poll path does, before unlocking sends.
            const freshData = await fetchSession();
            if (cancelled) return;
            if (freshData) latest.current.setSession(freshData);
          }
          if (taskStatus.status === "failed" && !taskStatus.rescuePending) {
            analytics.capture("chat_task_failed", {
              session_id: sessionId,
              task_id: taskStatus.taskId,
              failure_kind: "backend_task_failed",
              source: "reconnect",
              error_message: (taskStatus.error || "").slice(0, 500),
            });
            if (!taskStatus.rescued) latest.current.setSession(prev => appendErrorMessage(prev, turnFailureLine(taskStatus.error, intlRef.current)));
          }
        } catch (err) {
          if (cancelled) return;
          analytics.capture("chat_task_polling_error", {
            session_id: sessionId,
            source: "reconnect",
            http_status: httpStatusOf(err),
            error_message: errorMessageOf(err),
          });
        }
      } catch (err) {
        if (cancelled) return;
        analytics.capture("session_load_failed", {
          session_id: sessionId,
          http_status: httpStatusOf(err),
          error_message: errorMessageOf(err),
        });
        setError(intlRef.current.formatMessage({
          id: "chat.error.load_failed", defaultMessage: "Failed to load session. Please try again.",
        }));
      } finally {
        releaseGate();
        if (!cancelled) setIsLoading(false);
      }
    }

    void initialFetch();
    return () => { cancelled = true; releaseGate(); };
    // Callbacks and surface are read from latest; only another session restarts loading.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fetchSession, sessionId]);

  return { isLoading, isStartingTurn, notFound, error, reconnectGateRef };
}
