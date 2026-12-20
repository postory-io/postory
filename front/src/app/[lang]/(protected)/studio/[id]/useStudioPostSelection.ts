"use client";

import { useCallback, useRef, type Dispatch, type SetStateAction } from "react";
import { useIntl } from "react-intl";
import { toast } from "sonner";
import analytics from "@/lib/analytics";
import { dismissArchiveOffer, getSession, selectSessionPost } from "@/services/sessions";
import { inBoardOrder, storedSelection, withSelection } from "@/components/chat/boardSelection";
import { ApiError, isLimitError } from "@/services/api";
import { apiErrorMessage } from "@/components/post/composerApiMessage";
import { isRetryableStudioMutation, studioMutationError } from "@/lib/studioMutationError";
import { chatSendErrorMessage, isShownInChat } from "@/components/chat/chatSendError";
import type { ChatInputOptions } from "@/components/chat/ChatInput";
import type { ChatInputStateResult } from "@/hooks/useChatInputState";
import type { useChatSession } from "@/hooks/chat/useChatSession";
import type { ConnectorDecision, ImageTurnRequest, ReplySendItem, SessionDetail } from "@/types/session";

interface StudioPostSelectionOptions {
  sessionId: string;
  session: SessionDetail | null;
  setSession: Dispatch<SetStateAction<SessionDetail | null>>;
  isProcessing: boolean;
  send: ReturnType<typeof useChatSession>["send"];
  chatInputState: ChatInputStateResult;
}

export function useStudioPostSelection({ sessionId, session, setSession, isProcessing, send, chatInputState }: StudioPostSelectionOptions) {
  const intl = useIntl();
  const { formatMessage } = intl;
  // A refused select of a post archived elsewhere (code post_not_selectable): the
  // card is stale, so the board is reloaded from the server and the card drops,
  // rather than staying clickable with the same refusal until a reload.
  const reloadIfStaleCard = useCallback((err: unknown, stillCurrent: () => boolean) => {
    if (!(err instanceof ApiError) || err.code !== "post_not_selectable") return;
    void getSession(sessionId)
      .then(fresh => { if (stillCurrent()) setSession(fresh); })
      .catch(reloadErr => console.error("Failed to reload session after a stale select:", reloadErr));
  }, [sessionId, setSession]);

  // The selection's writes, in a queue: one request at a time, the next only after the
  // answer to the one before, carrying the newest list — so the server never ends on an older one.
  // Optimistic: the cards and the composer's chip change on the click. Only the last write's answer
  // lands; a failure puts back the selection the server last confirmed. `selectSeqRef` counts the
  // writes asked, so a stale reload never lands over a newer click.
  const selectSeqRef = useRef(0);
  const wantedRef = useRef<string[] | null>(null);
  const confirmedRef = useRef<string[]>([]);
  const drainRef = useRef<Promise<boolean> | null>(null);
  /** The queue running, started when idle; resolves once it is empty: true unless its last write failed. */
  const kick = useCallback((): Promise<boolean> => {
    if (drainRef.current) return drainRef.current;
    drainRef.current = (async () => {
      let ok = true;
      try {
        while (wantedRef.current) {
          const ids = wantedRef.current;
          wantedRef.current = null;
          const seq = selectSeqRef.current;
          try {
            const updated = await selectSessionPost(sessionId, ids);
            confirmedRef.current = storedSelection(updated);
            ok = true;
            if (seq === selectSeqRef.current) setSession(updated);
          } catch (err) {
            ok = false;
            // A coded refusal (409: a turn still running, a post off the board) is expected:
            // said by the toast, not reported.
            if (!isRetryableStudioMutation(err)) console.error("Failed to select post:", err);
            if (seq === selectSeqRef.current) {
              setSession(prev => prev ? withSelection(prev, confirmedRef.current) : prev);
            }
            toast.error(studioMutationError(err, formatMessage({ id: "post_studio.post.select_failed", defaultMessage: "Could not select post. Try again." }), formatMessage));
            reloadIfStaleCard(err, () => seq === selectSeqRef.current);
          }
        }
      } finally {
        // No await between the empty check and here: a list asked after it starts a new run.
        drainRef.current = null;
      }
      return ok;
    })();
    return drainRef.current;
  }, [sessionId, setSession, formatMessage, reloadIfStaleCard]);
  /** Write `ids` as the whole selection (through the queue); resolves true once the queue is empty and its last write held. */
  const writeSelection = useCallback((ids: string[]): Promise<boolean> => {
    if (!drainRef.current) confirmedRef.current = storedSelection(session);
    selectSeqRef.current += 1;
    wantedRef.current = ids;
    setSession(prev => prev ? withSelection(prev, ids) : prev);
    return kick();
  }, [session, setSession, kick]);
  /** The selection's writes done (none in flight); true unless the last one failed. Every turn's send waits on it. */
  const selectionSettled = useCallback(async (): Promise<boolean> => (drainRef.current ? drainRef.current : true), []);

  // A card's checkbox: ticks or unticks that post, the others kept. Never while a turn runs (the server refuses it).
  const toggleSelect = useCallback((postId: string) => {
    if (!sessionId || !session || isProcessing) return;
    const current = storedSelection(session);
    const next = current.includes(postId) ? current.filter(id => id !== postId) : inBoardOrder(session.posts, [...current, postId]);
    void writeSelection(next);
  }, [sessionId, session, isProcessing, writeSelection]);
  // The badge's ×, the panel's "N selected ×": nothing selected.
  const clearSelection = useCallback(() => {
    if (!sessionId || !session || isProcessing || storedSelection(session).length === 0) return;
    void writeSelection([]);
  }, [sessionId, session, isProcessing, writeSelection]);

  // A Recreate turn replaces the post the SERVER holds as selected, so it first
  // selects the card it names (none: the whole board, so any selection is cleared),
  // through the same queue: the same id is a no-op, and a card archived in another tab
  // (the server's selection then null) is refused with post_not_selectable — said, the
  // board reloaded, no turn sent, nothing billed. Without it that turn replaced posts
  // the user never chose.
  const confirmSelection = useCallback(async (postId: string | null): Promise<boolean> => {
    if (postId === null && storedSelection(session).length === 0) return selectionSettled();
    return writeSelection(postId ? [postId] : []);
  }, [session, selectionSettled, writeSelection]);

  // A card's image turn: a result's Regenerate (sent from the
  // composer with its words unchanged) or Try again, an offer's Generate. Its request is
  // the turn's (`intent: "generate_image"`, `image`); the bubble shows the prompt. A
  // refusal is thrown back to the caller.
  const sendImageTurn = useCallback(
    (image: ImageTurnRequest) => send({
      message: image.prompt, model: chatInputState.state.selectedModel, intent: "generate_image", image,
    }),
    [send, chatInputState.state.selectedModel],
  );

  // The composer's turns. A Recreate… left in it and sent unchanged (`recreateTurn`: a
  // post card's or the quick action's) is the Recreate request (intent "recreate"): what it
  // replaces is the request's, never the model's reading of the words, and
  // its post is selected first. Edited, it is a plain message the agent reads. A card's
  // Regenerate left in the composer and sent unchanged is its image turn (`imageTurn`).
  // An empty Send sends nothing (the composer holds it). While a turn runs, the hook
  // refuses or queues the send, so no select is tried then. False: nothing was sent.
  const handleSendMessage = useCallback(
    async (options: Pick<ChatInputOptions, "message" | "model" | "modelOnce" | "readyText" | "intent" | "translateLanguages" | "photos" | "attachedPosts" | "imageDefaults" | "videoDefaults" | "skills" | "elementItems" | "imageTurn" | "recreateTurn">): Promise<boolean> => {
      if (options.imageTurn) {
        await selectionSettled();
        // A credit refusal is the limit dialog's (as the card's own press was); any other is the composer's to say.
        await sendImageTurn(options.imageTurn).catch((err: unknown) => {
          if (!isLimitError(err)) throw err;
        });
        return true;
      }
      const { recreateTurn, ...turn } = options;
      if (recreateTurn?.several) {
        // Several ticked: "Recreate posts 1 and 3" goes as words the agent reads, never intent
        // "recreate" — that intent with no single post selected replaces the whole board.
        await selectionSettled();
        await send(turn);
        return true;
      }
      if (recreateTurn) {
        // A refused select (said by its toast) sends nothing: false keeps the composer's words
        // and skills as they were (R2-18); while a turn runs the hook refuses or queues it.
        if (!isProcessing && !(await confirmSelection(recreateTurn.postId))) return false;
        await send({ ...turn, intent: "recreate" });
        return true;
      }
      await selectionSettled();
      await send(turn);
      return true;
    },
    [send, sendImageTurn, isProcessing, confirmSelection, selectionSettled],
  );

  // A button's turn (the archive offer, the placing button): its text was never typed, so
  // nothing is kept; a refusal is said by its code, as the composer says it — unless the
  // chat already shows it as "Not sent." (Try again, Edit).
  const sendButtonTurn = useCallback(
    async (options: Parameters<typeof send>[0]) => {
      await selectionSettled(); // a tick just made reaches the server first
      return send(options).catch((err: unknown) => {
        if (!isShownInChat(err)) toast(chatSendErrorMessage(err, formatMessage));
      });
    },
    [send, formatMessage, selectionSettled],
  );

  // A card's plain request (an image's Save as character): its words go as a message the agent reads.
  const handleButtonMessage = useCallback((label: string) => {
    void sendButtonTurn({ message: label, model: chatInputState.state.selectedModel });
  }, [sendButtonTurn, chatInputState.state.selectedModel]);

  // The archive offer's "Archive N posts": its click is the request, spending that
  // offer only (a stale tab's card archives nothing); the label is only the text shown.
  const handleArchiveOffer = useCallback((offerId: string, label: string) => {
    void sendButtonTurn({ message: label, model: chatInputState.state.selectedModel, intent: "archive_posts", offerId });
  }, [sendButtonTurn, chatInputState.state.selectedModel]);

  // The archive offer's Cancel: nothing is archived, the card reads cancelled.
  const handleDismissArchiveOffer = useCallback((offerId: string) => {
    dismissArchiveOffer(sessionId, offerId).then(setSession).catch((err: unknown) => {
      toast.error(apiErrorMessage(err, formatMessage({ id: "studio.archive_offer.dismiss_failed", defaultMessage: "Couldn't cancel it. Try again." }), intl));
    });
  }, [sessionId, setSession, formatMessage, intl]);

  // A publish confirmation's Publish now: spends that card's offer only.
  const handlePublishNow = useCallback((offerId: string, label: string) => {
    void sendButtonTurn({ message: label, model: chatInputState.state.selectedModel, intent: "publish_now", offerId });
  }, [sendButtonTurn, chatInputState.state.selectedModel]);

  // A connector approval card's button: its click is the decision on that pending call only.
  const handleConnectorDecision = useCallback((offerId: string, decision: ConnectorDecision, label: string) => {
    void sendButtonTurn({
      message: label, model: chatInputState.state.selectedModel, intent: "connector_approval", offerId, connectorDecision: decision,
    });
  }, [sendButtonTurn, chatInputState.state.selectedModel]);

  // A reply card's Send: spends that card's offer with the ticked replies as edited.
  const handleReplySend = useCallback((offerId: string, replies: ReplySendItem[], label: string) => {
    void sendButtonTurn({ message: label, model: chatInputState.state.selectedModel, intent: "reply_send", offerId, replies });
  }, [sendButtonTurn, chatInputState.state.selectedModel]);

  // The post card's placing button: queue it, offer to publish it now, save it as a draft
  // (for `connectionIds`, its version tab's account alone).
  const handlePlacePost = useCallback((intent: "queue_post" | "offer_publish" | "save_post", postId: string, label: string, connectionIds?: string[]) => {
    void sendButtonTurn({ message: label, model: chatInputState.state.selectedModel, intent, postIds: [postId], connectionIds });
  }, [sendButtonTurn, chatInputState.state.selectedModel]);

  // A card's Format: the card's open edits saved first, then one button turn naming the
  // post (`intent: "format_post"`) — the server formats it in place and writes the reply line. A second
  // click while the flush or the turn runs is dropped; a credit refusal is the chat's limit notice, as Send's.
  const formatInFlight = useRef(false);
  const handleFormatPost = useCallback(async (postId: string, flush: () => Promise<boolean>) => {
    if (isProcessing || formatInFlight.current) return;
    formatInFlight.current = true;
    try {
      const post = session?.posts.find((p) => p.id === postId);
      analytics.capture("chat_format_clicked", {
        account_count: Object.keys(post?.perConnectionSettings ?? {}).length || (post?.socialConnectionId ? 1 : 0),
        is_thread: !!post && (post.isThread || (post.parts?.length ?? 0) > 1),
      });
      if (!(await flush())) return;
      await sendButtonTurn({
        message: formatMessage({ id: "posts.card.format", defaultMessage: "Fix & Format" }),
        model: chatInputState.state.selectedModel, intent: "format_post", postIds: [postId],
      });
    } finally {
      formatInFlight.current = false;
    }
  }, [isProcessing, session?.posts, sendButtonTurn, formatMessage, chatInputState.state.selectedModel]);

  return {
    sendImageTurn, toggleSelect, clearSelection, selectionSettled,
    handleSendMessage, handleArchiveOffer,
    handleDismissArchiveOffer, handlePublishNow, handlePlacePost, handleReplySend, handleFormatPost, handleConnectorDecision,
    handleButtonMessage,
  };
}
