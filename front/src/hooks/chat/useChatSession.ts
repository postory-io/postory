"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import analytics from "@/lib/analytics";
import { toast } from "sonner";
import { useIntl } from "react-intl";

import { PUBLISH_BATCH_FINISHED_EVENT } from "@/components/PublishTaskProvider";
import { PENDING_IMAGE_REQUEST, type PendingMessage } from "@/components/chat/MessageList";
import { ApiError } from "@/services/api";
import { useOpensOthersChats } from "@/edition/foreignAccess";
import { cancelTask, getTaskStatus } from "@/services/sessions";
import { elementPreviews } from "@/components/elements/elementReferences";
import { ChatTurnBusy, chatSendErrorMessage, isMessageRefusal, markShownInChat } from "@/components/chat/chatSendError";
import { bubbleSlugs } from "./pendingTurn";
import { sendUntilFree } from "./sendUntilFree";
import type {
  ChatSendOptions,
  UseChatSessionOptions,
  UseChatSessionResult,
} from "./chatSessionTypes";
import { CLOSING_ONLY, useInitialChatSession } from "./useInitialChatSession";
import { isTurnMessage, newClientTurnId, turnHasActivity, turnPhotoFields, type SentTurn } from "./turnActivity";
import { useTurnBroadcast } from "./useTurnBroadcast";
import { useChatResync } from "./useChatResync";
import { useBoardPostSync } from "./useBoardPostSync";
import { useConnectOffer } from "./useConnectOffer";
import { startWaitingPoll, type WaitingPoll } from "./waitingPoll";
import {
  appendErrorMessage,
  turnFailureLine,
  errorMessageOf,
  handleSessionUnauthorized,
  httpStatusOf,
  loadSession,
  reportPollingError,
  reportSendFailure,
} from "./chatSessionErrors";
import type { SessionDetail } from "@/types/session";
import { hasDrawingImage } from "@/components/chat/cards/imageCardTurns";
import { useDrawnImageCharges } from "./useDrawnImageCharges";
import { imageDefaults } from "@/components/media/aiImageMemory";

const TASK_POLL_INTERVAL_MS = 2000;
/** `fastFirstStatus`: after a send, poll this often until the turn's first activity
 *  ("Analyzing request...", ~0.5 s after dispatch) or the window's end; then 2 s. */
const FAST_POLL_INTERVAL_MS = 400;
const FAST_POLL_WINDOW_MS = 5000;
const TASK_POLL_TIMEOUT_MS = 620 * 1000; // Backend's 540s recovery decides first
/** An image card still drawing with no turn running (a Stop leaves its draw going):
 *  the chat re-reads itself this often, for at most the window — past the backend's
 *  5 min stale close (`jobs.STALE_AFTER`) every card reads made or failed. */
export const DRAWING_REFRESH_MS = 4000;
export const DRAWING_REFRESH_WINDOW_MS = 6 * 60 * 1000;

/**
 * The session state machine of the post studio chat: load, send, poll, cancel, retry, and the error/limit/auth handling around
 * those. Anything post-specific (the posts panel, publish, drafts, history) stays in
 * the page; `session.posts` is read only to keep the saved posts in step (`useBoardPostSync`).
 *
 * A turn is over only when the backend says so: its task is no longer running AND
 * no rescue is still writing its closing line (`rescuePending`). A Stop or a dead
 * worker ends the task first and closes the transcript a moment later, so the poll
 * keeps running across that gap and the user's message and the closing line show
 * live, never only after a reload. A `waitForTurnEnd` status
 * holds through that gap and answers when the line is written.
 */
export function useChatSession(
  sessionId: string,
  { expectedSurface, buildSendConfig, onTurnComplete, onFailedDisplaced, fastFirstStatus = false, waitForTurnEnd = false }: UseChatSessionOptions,
): UseChatSessionResult {
  const intl = useIntl();
  const { formatMessage } = intl;
  // Read by the poll loop, which a language change must not restart.
  const intlRef = useRef(intl);
  useEffect(() => { intlRef.current = intl; }, [intl]);

  const [session, setSession] = useState<SessionDetail | null>(null);
  const opensOthersChats = useOpensOthersChats();
  // Another user's chat (a read-only view): its task read is the owner's and 404s.
  const othersRef = useRef(false);
  useEffect(() => { othersRef.current = session?.isOwner === false; }, [session?.isOwner]);
  const [pendingMessage, setPendingMessage] = useState<PendingMessage | null>(null);
  const [isSending, setIsSending] = useState(false);
  const [activeTaskId, setActiveTaskId] = useState<string | null>(null);
  // Stop was pressed (or remembered before the task came) and the turn has not closed yet: "Stopping…".
  const [isStopping, setIsStopping] = useState(false);
  /** The turn is in the queue, not started (`TaskStatus.queued`). */
  const [isQueued, setIsQueued] = useState(false);
  const { showConnectModal, setShowConnectModal, offerConnect } = useConnectOffer(expectedSurface);

  const pollIntervalRef = useRef<NodeJS.Timeout | null>(null);
  const fastTimersRef = useRef<NodeJS.Timeout[]>([]);
  // One object per poll loop: a fast poll resolving after its loop stopped (the
  // turn ended, or a new one started) schedules nothing.
  const pollLoopRef = useRef<object | null>(null);
  const pollNowRef = useRef<(() => unknown) | null>(null);
  const waitingPollRef = useRef<WaitingPoll | null>(null);
  const pollStartRef = useRef<number>(0);
  const lastSendOptionsRef = useRef<ChatSendOptions | null>(null);
  // The pending bubble's turn: cleared once the transcript holds its user message (no disappear/reappear).
  const pendingTurnRef = useRef<SentTurn | null>(null);
  // Stop pressed while the send was still in flight: honoured once its task id
  // arrives (the button shows from the first click, so it must do something).
  const stopRequestedRef = useRef(false);
  // A cancel was sent, or a rescue was seen writing: the transcript closes this
  // turn itself, so its end is re-read and no error bubble is added beside it.
  const closingRef = useRef(false);
  const stoppingRef = useRef(false);
  // A send pressed while a stopped turn was still closing: it goes out the moment
  // the turn ends (endTurn), never dropped. One at a time.
  const turnEndWaitersRef = useRef<Array<() => void>>([]);
  const queuedSendRef = useRef(false);
  // Latest callbacks, so the poll loop never has to be rebuilt when they change.
  // Set after each commit, before any effect or event reads them (refs are not written during render).
  const buildSendConfigRef = useRef(buildSendConfig);
  const onTurnCompleteRef = useRef(onTurnComplete);
  const onFailedDisplacedRef = useRef(onFailedDisplaced);
  // The bubble on screen, for a send that waited out a closing turn (its own closure is older).
  const pendingMessageRef = useRef(pendingMessage);
  useLayoutEffect(() => {
    buildSendConfigRef.current = buildSendConfig;
    onTurnCompleteRef.current = onTurnComplete;
    onFailedDisplacedRef.current = onFailedDisplaced;
    pendingMessageRef.current = pendingMessage;
  });

  const fetchSession = useCallback(() => loadSession(sessionId), [sessionId]);

  const refresh = useCallback(async () => {
    const data = await fetchSession().catch(() => null);
    if (data) setSession(data);
  }, [fetchSession]);

  useEffect(() => {
    const handleBatchFinished = () => { void refresh(); };
    window.addEventListener(PUBLISH_BATCH_FINISHED_EVENT, handleBatchFinished);
    return () => window.removeEventListener(PUBLISH_BATCH_FINISHED_EVENT, handleBatchFinished);
  }, [refresh]);

  const stopPolling = useCallback(() => {
    if (pollIntervalRef.current) {
      clearInterval(pollIntervalRef.current);
      pollIntervalRef.current = null;
    }
    fastTimersRef.current.forEach(clearTimeout);
    fastTimersRef.current = [];
    waitingPollRef.current?.stop();
    waitingPollRef.current = null;
    pollLoopRef.current = null;
    pollNowRef.current = null;
  }, []);

  /**
   * The turn is over: no task, no pending bubble, nothing left to close. A "Not sent." bubble is
   * never this turn's (another tab's ran here): it stays, unless `shown`, the transcript, has its
   * message after all (its send's answer was lost on the way).
   */
  const endTurn = useCallback((shown?: SessionDetail | null) => {
    stopPolling();
    setIsQueued(false);
    setPendingMessage((prev) => (prev?.failed && !shown?.messages.some((m) => m.clientTurnId && m.clientTurnId === prev.clientTurnId) ? prev : null));
    pendingTurnRef.current = null;
    setActiveTaskId(null);
    stopRequestedRef.current = false;
    closingRef.current = false;
    stoppingRef.current = false;
    setIsStopping(false);
    const waiters = turnEndWaitersRef.current;
    turnEndWaitersRef.current = [];
    waiters.forEach(resolve => resolve());
  }, [stopPolling]);

  /**
   * Poll the turn until the backend says it is over. `turn` — the one a send just
   * dispatched — starts it at the fast cadence on a `fastFirstStatus` host;
   * a reconnect or a closing-only poll always runs at the steady one.
   */
  const startTaskPolling = useCallback((taskId: string, turn?: SentTurn) => {
    if (pollLoopRef.current) return; // Already polling
    const loop = {};
    pollLoopRef.current = loop;

    // CLOSING_ONLY too: the turn is still on screen as running until it closes.
    setActiveTaskId(taskId);
    pollStartRef.current = Date.now();

    /** A transcript of the running turn: shown, and the pending bubble cleared once it holds it. */
    const showRunning = (data: SessionDetail) => {
      setSession(data);
      const pending = pendingTurnRef.current;
      if (pending && data.messages.some(m => isTurnMessage(m, pending))) {
        setPendingMessage(null);
        pendingTurnRef.current = null;
      }
    };

    /**
     * Resolves to the transcript it showed while the turn still runs, else null.
     * `waitMs` (a `waitForTurnEnd` cycle): the status waits up to that long for the
     * turn's end, so the transcript read beside it is shown as soon as it arrives.
     */
    const poll = async (waitMs = 0): Promise<SessionDetail | null> => {
      try {
        // Safety timeout — stop polling if task is stuck for too long
        if (Date.now() - pollStartRef.current > TASK_POLL_TIMEOUT_MS) {
          analytics.capture("chat_task_failed", {
            session_id: sessionId,
            task_id: taskId,
            failure_kind: "frontend_poll_timeout",
            elapsed_ms: Date.now() - pollStartRef.current,
          });
          setSession(prev => appendErrorMessage(prev, intlRef.current.formatMessage({
            id: "chat.error.turn_timed_out", defaultMessage: "The request timed out. Please try again.",
          })));
          endTurn();
          return null;
        }

        // Fetch task status and session in parallel to cut latency
        const [taskStatus, data] = await Promise.all([
          waitMs ? getTaskStatus(sessionId, waitMs) : getTaskStatus(sessionId),
          waitMs
            ? fetchSession().then(read => {
              if (read && pollLoopRef.current === loop) showRunning(read);
              return read;
            })
            : fetchSession(),
        ]);
        // A poll held past its loop's end (the turn already closed, or a new one
        // began) is stale: what it read must not overwrite the closed turn.
        if (pollLoopRef.current !== loop) return null;
        if (taskStatus.rescuePending) closingRef.current = true;

        // Not started yet (no free worker): the page says it waits.
        setIsQueued(taskStatus.status === "processing" && !!taskStatus.queued);
        if (taskStatus.status === "processing" || taskStatus.rescuePending) {
          // Still running, or stopped and still writing its closing line — show
          // incremental updates (tool calls, thoughts) and keep polling.
          if (!data) return null;
          showRunning(data);
          return data;
        }

        // The turn is over: read the transcript once more AFTER the status (closing line, reply, receipts). The read
        // beside it can predate the turn's last write: a fast Queue turn showed its reply with no receipt.
        const closed = closingRef.current || taskStatus.rescued;
        const fresh = (await fetchSession()) ?? data;
        if (pollLoopRef.current !== loop) return null;

        if (taskStatus.status === "failed") {
          analytics.capture("chat_task_failed", {
            session_id: sessionId,
            task_id: taskStatus.taskId ?? taskId,
            failure_kind: "backend_task_failed",
            error_message: (taskStatus.error || "").slice(0, 500),
            elapsed_ms: Date.now() - pollStartRef.current,
            closed_in_transcript: closed,
          });
          // The rescue's line already says what happened: one message, not two.
          setSession(prev => (closed ? fresh ?? prev : appendErrorMessage(fresh ?? prev, turnFailureLine(taskStatus.error, intlRef.current))));
        } else if (fresh) {
          setSession(fresh);
          onTurnCompleteRef.current?.(fresh);
          offerConnect();
        }
        endTurn(fresh);
        return null;
      } catch (err) {
        // Token expired/invalidated mid-poll → stop polling and redirect to
        // /login (an unverified email → /app, still signed in) instead of
        // reporting an auth failure as an app error.
        if (err instanceof ApiError && err.status === 401) {
          stopPolling();
          handleSessionUnauthorized(err);
          return null;
        }
        reportPollingError(err, {
          sessionId,
          taskId,
          elapsedMs: Date.now() - pollStartRef.current,
        });
        return null;
      }
    };

    const steady = () => pollIntervalRef.current !== null || waitingPollRef.current !== null;
    /** The steady cadence, once; taken over from a stalled fast poll it polls at once. */
    const pollSteadily = (stalled = false) => {
      if (pollLoopRef.current !== loop || steady()) return;
      fastTimersRef.current.forEach(clearTimeout);
      fastTimersRef.current = [];
      if (waitForTurnEnd) {
        // Its first cycle reads at once (waitingPoll.ts).
        const waiting = startWaitingPoll({
          isCurrent: () => pollLoopRef.current === loop, poll, cycleMs: TASK_POLL_INTERVAL_MS,
        });
        waitingPollRef.current = waiting;
        pollNowRef.current = waiting.pollNow;
        return;
      }
      if (stalled) void poll();
      pollIntervalRef.current = setInterval(() => void poll(), TASK_POLL_INTERVAL_MS);
    };

    // Fire the first poll immediately so the "processing" state and the
    // earliest progress (e.g. "Analyzing request...") surface without waiting
    // a full TASK_POLL_INTERVAL_MS. Safe: the per-session task key is set
    // synchronously by the send endpoint, so a freshly-dispatched task reads
    // back as "processing" (never "none"/"completed"), and polling continues.
    pollNowRef.current = poll;
    if (!fastFirstStatus || !turn) {
      if (!waitForTurnEnd) void poll();
      pollSteadily();
      return;
    }

    // Fast start: each poll is scheduled after the previous one returned, so none
    // overlap and none applies out of order. It ends at the turn's first activity
    // or after FAST_POLL_WINDOW_MS; a poll that never returns cannot hold the turn,
    // the steady cadence starts on its own one interval after the window.
    const fastUntil = Date.now() + FAST_POLL_WINDOW_MS;
    fastTimersRef.current.push(setTimeout(() => pollSteadily(true), FAST_POLL_WINDOW_MS + TASK_POLL_INTERVAL_MS));
    const pollFast = async () => {
      const data = await poll();
      if (pollLoopRef.current !== loop || steady()) return;
      if ((data && turnHasActivity(data.messages, turn)) || Date.now() >= fastUntil) {
        pollSteadily();
        return;
      }
      fastTimersRef.current.push(setTimeout(pollFast, FAST_POLL_INTERVAL_MS));
    };
    void pollFast();
  }, [sessionId, fetchSession, stopPolling, endTurn, offerConnect, fastFirstStatus, waitForTurnEnd]);

  /**
   * Cancel the running task. The turn stays open until the backend has closed it
   * (the user's message and "Run cancelled." in the transcript): the poll ends it.
   */
  const cancelRun = useCallback(async () => {
    // Already stopping, or the turn is already closing on its own.
    if (!sessionId || stoppingRef.current || closingRef.current) return;
    stoppingRef.current = true;
    try {
      const result = await cancelTask(sessionId);
      // The worker may have completed between click and request. Show the
      // actual outcome; the poll below reads whichever end it reached.
      if (result.status === "no_task") {
        setIsStopping(false);
        toast.info(formatMessage({ id: "post_studio.post.run_finished", defaultMessage: "It had already finished." }));
      } else closingRef.current = true;
    } catch (err) {
      stoppingRef.current = false;
      setIsStopping(false);
      const httpStatus = httpStatusOf(err);
      analytics.capture("chat_cancel_failed", {
        session_id: sessionId,
        http_status: httpStatus,
        error_message: errorMessageOf(err),
      });
      if (!(err instanceof ApiError && err.status === 409)) console.error("Failed to cancel task:", err);
      const fallback = formatMessage({ id: "post_studio.post.stop_failed", defaultMessage: "Couldn't stop generation. Try again." });
      toast.error(err instanceof ApiError && err.status === 409
        ? formatMessage({ id: "post_studio.post.stop_not_yet", defaultMessage: "This step can't be stopped. It will finish shortly." })
        : fallback);
      await refresh();
      return;
    }
    if (pollNowRef.current) void pollNowRef.current();
    else startTaskPolling(CLOSING_ONLY);
  }, [sessionId, formatMessage, refresh, startTaskPolling]);

  /** A send returned its task: poll it — or stop it, when Stop came first. */
  const onDispatched = useCallback((taskId: string, turn: SentTurn) => {
    startTaskPolling(taskId, turn);
    if (stopRequestedRef.current) void cancelRun();
  }, [startTaskPolling, cancelRun]);

  const stop = useCallback(async () => {
    if (!sessionId) return;
    if (!activeTaskId) {
      // Pressed while the send is still in flight: there is no task to cancel
      // yet. Honoured the moment the send returns one (`onDispatched`).
      if (isSending) {
        stopRequestedRef.current = true;
        setIsStopping(true);
      }
      return;
    }
    if (!closingRef.current) setIsStopping(true);
    await cancelRun();
  }, [activeTaskId, isSending, sessionId, cancelRun]);

  /**
   * One send — the composer's or the first turn a landing page handed over.
   * Returns the error a caller should re-throw (none for a handled plan limit).
   */
  const dispatchSend = useCallback(async (
    turn: SentTurn,
    request: Parameters<typeof sendUntilFree>[1],
    isInitial: boolean,
  ): Promise<{ thrown: unknown } | null> => {
    try {
      const { taskId, session: updatedSession } = await sendUntilFree(sessionId, request);
      if (taskId) {
        analytics.capture("chat_message_sent", {
          session_id: sessionId,
          message_length: turn.content.length,
          is_initial_message: isInitial,
          surface: expectedSurface,
        });
        // Keep pendingMessage visible — polling clears it once the server
        // data includes the user message.
        pendingTurnRef.current = turn;
        onDispatched(taskId, turn);
      } else {
        // No task (e.g. rate limit error) — update session and clear pending
        if (updatedSession) setSession(updatedSession);
        setPendingMessage(null);
        pendingTurnRef.current = null;
      }
      return null;
    } catch (err) {
      stopPolling();
      const { limitDetail, isConflict } = reportSendFailure(err, {
        sessionId, isInitial, messageLength: turn.content.length, surface: expectedSurface,
      });
      if (request.image && !isInitial) {
        // An image turn a card's button sent: every refusal (credits, the hourly limit,
        // a photo gone) comes before anything is in the chat. The bubble goes; the card's
        // sender says why (a credit one: the limit dialog).
        setPendingMessage(null);
        pendingTurnRef.current = null;
        stopRequestedRef.current = false;
        setIsStopping(false);
        setActiveTaskId(null);
        return { thrown: err };
      }
      if (limitDetail) {
        // Plan limit reached — a friendly in-chat upgrade notice under the
        // user's message, not a red "failed" error. Expected business logic,
        // so not console.error'd (it would become product analytics noise).
        setPendingMessage(prev => prev ? { ...prev, limit: limitDetail } : null);
      } else if ((isConflict || isMessageRefusal(err)) && !isInitial) {
        // On 409, or a message refused for its length or its skills, just remove the optimistic
        // message: ChatInput puts the text back and its toast says why. A Retry
        // bubble would only be refused the same way.
        setPendingMessage(null);
      } else {
        console.error("[useChatSession] Failed to send message:", err);
        setPendingMessage(prev => prev ? { ...prev, failed: true } : null);
        // Its "Not sent." bubble holds the words (Try again, Edit): the composer keeps out of it.
        markShownInChat(err);
      }
      pendingTurnRef.current = null;
      stopRequestedRef.current = false;
      setIsStopping(false);
      setActiveTaskId(null);
      return limitDetail ? null : { thrown: err };
    } finally {
      setIsSending(false);
    }
  }, [sessionId, expectedSurface, stopPolling, onDispatched]);

  const { isLoading, isStartingTurn, notFound, error, reconnectGateRef } = useInitialChatSession({
    sessionId, expectedSurface, fetchSession, setSession, setPendingMessage, setIsSending,
    lastSendOptionsRef, closingRef, dispatchSend, startTaskPolling, viewerOpensOthers: opensOthersChats,
  });

  // Cleanup polling on unmount
  useEffect(() => stopPolling, [stopPolling]);
  // A turn on screen with no poll following it: effects re-run (Fast Refresh, a remount
  // keeping state) ran the cleanup above, so its end was never read and "The agent is
  // working…" + Stop stayed until a reload. Follow it again; a poll that finds
  // it over ends it as usual.
  useEffect(() => {
    if (activeTaskId && !pollLoopRef.current) startTaskPolling(activeTaskId);
  }, [activeTaskId, startTaskPolling]);

  const isProcessing = isSending || activeTaskId !== null;

  // A card whose image is still drawing after its turn ended (stopped, or an offer's
  // click): re-read until it is made or failed. A turn's own poll reads it while one runs;
  // a read in flight when a turn starts is dropped (the turn's poll owns the transcript).
  const drawing = hasDrawingImage(session?.messages);
  useEffect(() => {
    if (!drawing || isProcessing) return;
    let alive = true;
    const until = Date.now() + DRAWING_REFRESH_WINDOW_MS;
    const timer = setInterval(() => {
      if (Date.now() > until) {
        clearInterval(timer);
        return;
      }
      void fetchSession().then((data) => { if (alive && data) setSession(data); }).catch(() => {});
    }, DRAWING_REFRESH_MS);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [drawing, isProcessing, fetchSession]);

  useDrawnImageCharges(session?.messages);
  useTurnBroadcast(sessionId, isProcessing);

  // Another tab of this chat may have changed it (a turn, an edit, a delete): a tab that
  // comes back, or hears another tab's turn start or end, re-reads it — and follows a run
  // still going, as a reload would — so the user never acts on stale posts. Its own turn
  // already polls; a read that lands after this tab began one is dropped.
  const busyRef = useRef(false);
  useEffect(() => { busyRef.current = isProcessing; }, [isProcessing]);
  const resyncingRef = useRef(false);
  const resync = useCallback(async (onRead?: (data: SessionDetail) => void) => {
    const busy = () => busyRef.current || queuedSendRef.current || pollLoopRef.current !== null;
    if (!sessionId || resyncingRef.current || busy() || reconnectGateRef.current) return;
    resyncingRef.current = true;
    try {
      const [taskStatus, data] = await Promise.all([othersRef.current ? null : getTaskStatus(sessionId), fetchSession()]);
      if (busy()) return;
      if (data) {
        onRead?.(data);
        setSession(data);
      }
      if (!taskStatus) return;
      if (taskStatus.status === "processing" && taskStatus.taskId) {
        startTaskPolling(taskStatus.taskId);
      } else if (taskStatus.rescuePending) {
        closingRef.current = true;
        startTaskPolling(CLOSING_ONLY);
      }
    } catch {
      // A missed re-read changes nothing: the next return, turn or send reads again.
    } finally {
      resyncingRef.current = false;
    }
  }, [sessionId, fetchSession, startTaskPolling, reconnectGateRef]);
  useChatResync(sessionId, activeTaskId !== null, resync);
  useBoardPostSync(session, isProcessing, resync);

  const send = useCallback(async (options: ChatSendOptions) => {
    if (!sessionId) return;
    if (reconnectGateRef.current) throw new ChatTurnBusy();
    if (isSending || activeTaskId || queuedSendRef.current) {
      // A turn is on screen. One the user stopped is only closing: this send
      // waits for it and then goes out. Any other is refused out loud, so the
      // composer keeps the text — never cleared and dropped in silence.
      const closing = stopRequestedRef.current || stoppingRef.current || closingRef.current;
      if (!closing || queuedSendRef.current) throw new ChatTurnBusy();
      queuedSendRef.current = true;
      try {
        await new Promise<void>(resolve => { turnEndWaitersRef.current.push(resolve); });
      } finally {
        queuedSendRef.current = false;
      }
    }

    // A turn carries its own text or photos. An empty composer Send is its page's to
    // give a meaning (Studio: the Recreate turn, with its intent); with none it sends
    // nothing — never a "Recreate" text the model alone would decide on.
    const messageContent = options.message.trim();
    const photos = options.photos?.length ? options.photos : undefined;
    if (!messageContent && !photos) return;
    // This turn's bubble takes the place of a "Not sent." one: its words and photos go back to the
    // composer, for nothing else holds them. Its own Try again sends the same options.
    const displaced = pendingMessageRef.current;
    const lastOptions = lastSendOptionsRef.current;
    if (displaced?.failed && options !== lastOptions && !lastOptions?.button) onFailedDisplacedRef.current?.(displaced);
    lastSendOptionsRef.current = options;
    stopRequestedRef.current = false;
    setIsSending(true);
    const turn: SentTurn = { content: messageContent, clientTurnId: newClientTurnId() };
    setPendingMessage({
      content: messageContent, timestamp: new Date().toISOString(), clientTurnId: turn.clientTurnId, photos, attachedPosts: options.attachedPosts,
      ...(options.elementItems?.length ? { elementPhotos: elementPreviews(options.elementItems, photos) } : {}),
      ...(options.image ? { imageRequest: PENDING_IMAGE_REQUEST } : {}),
      ...bubbleSlugs(options.slugs ?? {
        skills: options.skills?.map((s) => s.slug) ?? [], elements: options.elementItems?.map((item) => item.slug) ?? [],
      }),
    });

    // The composer is synced from the session on load, so its state — empty values
    // included — is the config for this turn. Cleared values go out as null/[] rather
    // than being dropped, or the drawer's Clear buttons only ever hide the pill while
    // the agent keeps the old setting.
    const config = buildSendConfigRef.current?.() ?? {};
    const failure = await dispatchSend(turn, {
      message: messageContent,
      ...config,
      ...turnPhotoFields(turn, photos, options.attachedPosts),
      ...(options.model ? { model: options.model } : {}),
      ...(options.model && options.modelOnce ? { modelOnce: true } : {}),
      intent: options.intent, ...(options.readyText ? { readyText: true } : {}),
      ...(options.postIds ? { postIds: options.postIds } : {}), ...(options.offerId ? { offerId: options.offerId } : {}),
      ...(options.connectionIds?.length ? { connectionIds: options.connectionIds } : {}), ...(options.translateLanguages ? { translateLanguages: options.translateLanguages } : {}),
      ...(options.replies ? { replies: options.replies } : {}),
      ...(options.connectorDecision ? { connectorDecision: options.connectorDecision } : {}),
      // The message's skill chips, for this turn alone; `[]` from a composer holding
      // none, else a new chat's first turn takes the skills it was created with.
      ...(options.skills ? { skillIds: options.skills.map((s) => s.id) } : {}),
      // A card's press is its own request; any other message carries the image settings.
      ...(options.image ? { image: options.image, showLimitDialog: true } : { imageDefaults: options.imageDefaults ?? imageDefaults() }),
      ...(!options.image && options.videoDefaults ? { videoDefaults: options.videoDefaults } : {}),
    }, false);
    // A handled plan limit isn't a failure to propagate — it's already shown
    // in-chat. Re-throw everything else so callers' error handling is intact.
    if (failure) throw failure.thrown;
  }, [isSending, activeTaskId, sessionId, dispatchSend, reconnectGateRef]);

  // The failed bubble's Try again: the same turn again. Refused (a turn still running, the
  // 3-chat limit, a photo gone…), its bubble comes back and the reason is said — never lost.
  const retry = useCallback(() => {
    const opts = lastSendOptionsRef.current;
    const failed = pendingMessage?.failed ? pendingMessage : null;
    if (!opts || !failed) return;
    setPendingMessage(null);
    pendingTurnRef.current = null;
    void send(opts).catch((err: unknown) => {
      setPendingMessage(prev => prev ?? failed);
      toast(chatSendErrorMessage(err, formatMessage));
    });
  }, [send, pendingMessage, formatMessage]);

  /** The failed bubble's Edit: the bubble goes, its words and photos are the caller's to put back. */
  const discardFailed = useCallback((): PendingMessage | null => {
    const failed = pendingMessage?.failed ? pendingMessage : null;
    if (failed) {
      setPendingMessage(null);
      pendingTurnRef.current = null;
    }
    return failed;
  }, [pendingMessage]);

  return {
    session,
    setSession,
    isLoading,
    isStartingTurn,
    notFound,
    error,
    pendingMessage,
    isProcessing,
    isQueued,
    activeTaskId,
    showConnectModal,
    setShowConnectModal,
    send,
    stop,
    isStopping,
    retry,
    discardFailed,
    refresh,
  };
}
