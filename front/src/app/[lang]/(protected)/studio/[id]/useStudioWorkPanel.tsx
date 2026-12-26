"use client";

import analytics from "@/lib/analytics";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useIntl } from "react-intl";
import { toast } from "sonner";

import { receiptKey, StudioActionCards, type ReplyCardActions } from "@/components/chat/cards/StudioActionCards";
import { BoardPublishLines, boardPublishes } from "@/components/chat/cards/BoardPublishes";
import type { VideoCardActions } from "@/components/chat/cards/videoCardParts";
import { videoCardEdit } from "@/components/chat/cards/videoCardEdit";
import { photoVideoFill } from "@/components/chat/cards/videoCardFills";
import type { ImageCardActions } from "@/components/chat/cards/ImageResultCard";
import type { ImageOfferActions } from "@/components/chat/cards/ImageOfferLine";
import { imageOfferTurn } from "@/components/chat/cards/imageOfferTurns";
import { imageCardPhoto, imageCardPlannedTarget, imageCardRegenerateTurn, imageCardRetryTurn, placedOnOf } from "@/components/chat/cards/imageCardTurns";
import type { ChatImageActionsValue } from "@/components/chat/imageMode/ChatImageActionsContext";
import { defaultImageTarget } from "@/components/chat/imageMode/imageWhere";
import { useComposerImageSettings, type ComposerFill, type ComposerPhoto } from "@/components/chat/imageMode/useComposerImageSettings";
import { postsColumnVisible } from "@/components/chat/session/StudioPostsWorkspace";
import { apiErrorMessage } from "@/components/post/composerApiMessage";
import { DeliveryPlanConfirmDialog } from "@/components/post/DeliveryPlanConfirmDialog";
import { isBranded } from "@/components/post/tiktokAccount";
import { dayStartOf, weekStartOf } from "@/components/studio/workspace/planDates";
import { formatSlotTime } from "@/components/studio/workspace/placementText";
import { PlacementRetry } from "@/components/studio/workspace/PlacementRetry";
import { anotherAccountPlaced, placementFor } from "@/components/studio/workspace/accountPlacement";
import { CardQueueButton } from "@/components/studio/workspace/CardQueueButton";
import { IssuesBadge } from "@/components/post/IssuesBadge";
import { requestCardFocus } from "@/components/post/cardFocus";
import { ArrowLeft } from "lucide-react";
import { accountHandle, type PlanViewMode, type StudioWorkTab } from "@/components/studio/workspace/types";
import { platformName } from "@/components/connectors/processingIssue";
import { bringIntoView } from "@/lib/bringIntoView";
import { connectorNeedsReconnect } from "@/lib/connectorStatus";
import { isPublishableNetwork } from "@/lib/networkLimits";
import { platformName as networkDisplayName } from "@/lib/platformNames";
import { queueOffered } from "@/lib/postingSlots";
import { safeLocalStorage } from "@/lib/safeStorage";
import { STORAGE_KEYS } from "@/lib/storageKeys";
import { useHistoryOptional } from "@/contexts/HistoryContext";
import { useNetworks } from "@/contexts/NetworksContext";
import type { ConnectorResponse } from "@/types/connector";
import { ApiError } from "@/services/api";
import { cancelScheduledPost, scheduleDeliveries } from "@/services/scheduled-posts";
import { dismissReplyOffer, getSession, undoSettingsChange, undoSetupChange } from "@/services/sessions";
import { deleteChatPhoto } from "@/services/chatAttachments";
import type { StudioMediaActions } from "@/components/studio/workspace/StudioMediaTab";
import type { ActionCard, ChatMessage, ConnectorDecision, SessionPost, SessionPostPlacingActions } from "@/types/session";
import type { PostMedia } from "@/types/post";
import type { DropdownOption } from "@/types/reference";
import { recreateText } from "@/components/chat/quickActions/recreateText";
import { boardSelection } from "@/components/chat/boardSelection";

import { showReconnectToast } from "./reconnectToast";
import type { StudioProjectController } from "./useStudioProject";

/**
 * The accounts a board card's Queue or Publish now acts on, as the server
 * resolves them (`op_accounts.resolve_accounts`): the tab's account when the
 * turn names it, else the post's main account plus its targeted network versions.
 */
export function placingAccountIds(
  post: Pick<SessionPost, "socialConnectionId" | "perConnectionSettings" | "accountsCleared"> | undefined,
  scope: string[] | undefined,
  chatIds: readonly string[],
): string[] {
  if (scope?.length) return scope;
  // Its main account (the server writes it out on every post), else the chat's main one.
  const main = post?.socialConnectionId ?? (post?.accountsCleared ? undefined : chatIds[0]);
  const own = main ? [main] : [];
  const targeted = Object.entries(post?.perConnectionSettings ?? {})
    .filter(([, entry]) => entry?.target === true)
    .map(([id]) => id);
  return Array.from(new Set([...own, ...targeted]));
}

/** The parts of `post` that go out to account `id`: its own version, else the shared text. */
export function accountParts(post: Pick<SessionPost, "post" | "parts" | "perConnectionSettings">, id: string): string[] {
  const own = post.perConnectionSettings?.[id];
  if (own?.partsOverride?.length) return own.partsOverride;
  if (typeof own?.contentOverride === "string") return [own.contentOverride];
  return post.parts?.length ? post.parts : [post.post];
}

/** Those of `ids` whose token needs a reconnect (by `token_status`, never by text). */
export function accountsNeedingReconnect(ids: readonly string[], connectors: readonly ConnectorResponse[]): ConnectorResponse[] {
  return ids
    .map((id) => connectors.find((connector) => connector.id === id))
    .filter((connector): connector is ConnectorResponse => !!connector && connectorNeedsReconnect(connector));
}

/**
 * Those of `ids` on a network the user may not post to: not in their catalog (a
 * network in preview after their access went) or paused.
 */
export function accountsOffNetwork(ids: readonly string[], connectors: readonly ConnectorResponse[]): ConnectorResponse[] {
  return ids
    .map((id) => connectors.find((connector) => connector.id === id))
    .filter((connector): connector is ConnectorResponse => !!connector && !isPublishableNetwork(connector.platform));
}

/**
 * Where a receipt's delivery stands now, for the Plan: the first of its
 * deliveries still queued, at its account's time now (`currentTimes`), else the
 * time they all moved to (`currentAt`), else the time the receipt gave.
 */
export function receiptPlanTarget(card: ActionCard): { at: string; deliveryId: string } | null {
  const times = card.currentTimes ?? [];
  for (const [index, deliveryId] of card.scheduledPostIds.entries()) {
    const now = times.find((time) => time.connectionId === card.connectionIds[index]);
    if (now) return { at: now.at, deliveryId };
  }
  const deliveryId = card.scheduledPostIds[0];
  const at = card.currentAt ?? card.at;
  return deliveryId && at ? { at, deliveryId } : null;
}

/** Receipts of a post moved, unscheduled, restored, opened or archived: the panel opens on it at the turn's end. */
const ACTED_IN_WORDS: ReadonlySet<string> = new Set(["moved", "cancelled", "restored", "opened", "archived"]);
/** Receipts whose post the board now holds (put there by the turn): the Posts tab shows it. */
const ON_THE_BOARD: ReadonlySet<string> = new Set(["restored", "opened"]);

/** Whether a day (local midnight, ISO) is one of the seven from `weekStart`. */
function inWeek(day: string, weekStart: string): boolean {
  const start = new Date(weekStart);
  const at = new Date(day);
  return at >= start && at < new Date(start.getFullYear(), start.getMonth(), start.getDate() + 7);
}

/** The newest reply's index: only its offer buttons are live. A message no turn wrote (its `id`) is no reply. */
function lastAgentIndex(messages: ChatMessage[]): number {
  for (let i = messages.length - 1; i >= 0; i -= 1) if (messages[i].type === "agent" && !messages[i].id) return i;
  return -1;
}

/**
 * The Studio work panel's state: its tab (Posts | Plan), the Plan
 * week and the item a receipt points at, and the receipts under each reply.
 *
 * A turn that ends on a calendar view ("show my calendar next week") opens the
 * Plan tab at that week — the panel, never a card in the feed; any turn's end
 * reloads the week. A receipt's Cancel calls the REST cancel directly (no chat
 * turn); a pace refusal's "Schedule at …" schedules the draft at the time the
 * server named. A turn that acted on a post (a receipt naming it) opens the panel on
 * that post at its end. A card's placing button ("Queue ▾") sends a button turn naming its post; its
 * Publish now asks first, in a dialog naming the accounts (`publishDialog`), and that turn publishes.
 */
export function useStudioWorkPanel(controller: StudioProjectController) {
  const intl = useIntl();
  const { formatMessage } = intl;
  const {
    session, isProcessing, pendingMessage, connectors, setIsDesktopPanelOpen, setPostsSheetOpen,
    handlePlacePost, sessionId, setSession, sendImageTurn, handleDeletePhoto, chatInputState, handleReplySend,
    handleConnectorDecision, refresh, handleButtonMessage,
  } = controller;
  const chatAccountIds = chatInputState.state.selectedConnectionIds;
  const history = useHistoryOptional();
  const openHistory = history?.openHistory;
  // The turn's end shows History without a focus trap or overlay: the next click on the chat box lands.
  const peekHistory = history?.peekHistory;
  // The accounts of the post a receipt opened the Plan on, beside the composer's: a found post on
  // another account (or none picked) still shows in its week.
  const [receiptAccountIds, setReceiptAccountIds] = useState<string[]>([]);
  // Each post owns its accounts: the Plan shows the default's weeks, every post's own, and the unsent pick.
  const postsAccountIds = session?.postsConnectionIds;
  const planAccountIds = useMemo(
    () => [...new Set([...chatAccountIds, ...(postsAccountIds ?? []), ...receiptAccountIds])],
    [chatAccountIds, postsAccountIds, receiptAccountIds]);
  // Which networks the user may post to is their catalog's: re-render once it lands.
  const networks = useNetworks();

  // The composer's image settings: its icon's model, shape and
  // where, which every message carries; a result's Edit and a post card's buttons put
  // their photo or words in the composer.
  // The ticked posts: one is where an image goes by default, several keep it in the chat.
  const selectedPostIds = useMemo(() => boardSelection(session), [session]);
  const imageSettings = useComposerImageSettings({
    source: "composer_chat",
    posts: session?.posts ?? null,
    selectedPostIds,
    scope: sessionId,
  });
  const { fill: fillComposer } = imageSettings;
  /** A card's photo or words into the composer: in view (a phone's posts sheet closes) and focused. */
  const composeImage = useCallback((fill: ComposerFill) => {
    fillComposer(fill);
    if (!postsColumnVisible()) setPostsSheetOpen(false);
  }, [fillComposer, setPostsSheetOpen]);
  // Try again, Regenerate and Write a post put their words in the composer, never send:
  // the user sends or edits them. Try again's and Regenerate's words sent unchanged are their image turn;
  // with no number for the photo, the photo itself goes in the strip, never a blank "photo ".
  const imageActions = useMemo<ImageCardActions>(() => ({
    edit: (card) => {
      const photo = imageCardPhoto(card);
      composeImage({ source: "result_edit", editing: true, photos: photo ? [{ kind: "chat_photo", photo }] : [] });
    },
    retry: (card, resolution, slide) => {
      const posts = session?.posts ?? [];
      // A failed carousel slide goes back on its deck's post while that is on the board.
      const deck = slide && card.carouselPostId && posts.some((post) => post.id === card.carouselPostId)
        ? { kind: "post" as const, postId: card.carouselPostId }
        : null;
      // A version of an image stays in the chat unless its place was known.
      const target = deck ?? imageCardPlannedTarget(card, posts.map((post) => post.id))
        ?? (card.versionOf ? { kind: "chat" as const } : defaultImageTarget(posts, selectedPostIds));
      const turn = imageCardRetryTurn(card, target, resolution, slide);
      if (!turn) return;
      composeImage({
        source: "result_try_again",
        turn,
        text: formatMessage({ id: "chat.image.retry_turn", defaultMessage: "Try the image again" }),
      });
    },
    regenerate: (card, model) => {
      const turn = imageCardRegenerateTurn(card, model);
      if (!turn) return;
      const photo = card.photoN ? null : imageCardPhoto(card);
      // Another model is named in the words: sent as they are it draws there; edited, still there (the held turn's model).
      const other = model && model.id !== card.model ? model.label : null;
      composeImage({
        source: "result_regenerate",
        turn,
        ...(photo ? { photos: [{ kind: "chat_photo", photo }] } : {}),
        text: card.photoN
          ? other
            ? formatMessage({ id: "chat.image.regenerate_turn_with", defaultMessage: "Regenerate photo {n} with {model}" }, { n: card.photoN, model: other })
            : formatMessage({ id: "chat.image.regenerate_turn", defaultMessage: "Regenerate photo {n}" }, { n: card.photoN })
          : other
            ? formatMessage({ id: "chat.image.regenerate_this_turn_with", defaultMessage: "Regenerate this photo with {model}" }, { model: other })
            : formatMessage({ id: "chat.image.regenerate_this_turn", defaultMessage: "Regenerate this photo" }),
      });
    },
    writePost: (card) => {
      const photo = card.photoN ? null : imageCardPhoto(card);
      composeImage({
        ...(photo ? { photos: [{ kind: "chat_photo", photo }] } : {}),
        text: card.photoN
          ? formatMessage({ id: "chat.image.write_post_turn", defaultMessage: "Write a post for photo {n}" }, { n: card.photoN })
          : formatMessage({ id: "chat.image.write_post_this_turn", defaultMessage: "Write a post for this photo" }),
      });
    },
    makeVideo: (card) => {
      const photo = imageCardPhoto(card);
      if (photo) composeImage(photoVideoFill(photo, intl));
    },
    deletePhoto: handleDeletePhoto,
  }), [composeImage, handleDeletePhoto, formatMessage, intl, session?.posts, selectedPostIds]);
  // A reply's image offer: Generate is the image turn with the card's
  // request as Options… left it (a refusal is said on the card).
  const boardPostIds = useMemo(() => (session?.posts ?? []).map((post) => post.id), [session?.posts]);
  const imageOffers = useMemo<ImageOfferActions>(() => ({
    generate: async (card, choice) => {
      const turn = imageOfferTurn(card, choice);
      if (turn) await sendImageTurn(turn);
    },
  }), [sendImageTurn]);
  // A post card's Edit with AI: its image in the composer to say the change — a copy of
  // one of the chat's photos (an image turn placed it) as that photo; any other as its
  // library copy. The new one takes that media's place on this post alone, whatever other
  // posts hold it (`replaceMediaId`). Its Generate image: the words
  // that ask for one, ready to send or add to.
  const messages = session?.messages;
  const postImageActions = useMemo<ChatImageActionsValue>(() => ({
    forPost: (postId: string, media?: PostMedia) => {
      let photos: ComposerPhoto[] = [];
      if (media) {
        const card = (messages ?? []).flatMap((message) => message.cards ?? [])
          .find((c) => c.kind === "image" && c.chatPhotoId && placedOnOf(c).some((place) => place.mediaId === media.id));
        const photo = card ? imageCardPhoto(card) : null;
        if (photo) photos = [{ kind: "chat_photo", photo }];
        else if (media.assetId) photos = [{ kind: "library", assetId: media.assetId, url: media.publicUrl, name: media.fileName }];
      }
      if (media) {
        composeImage({ source: "edit_with_ai", editing: true, photos, replaceMediaId: media.id });
        return;
      }
      const n = (session?.posts ?? []).findIndex((post) => post.id === postId) + 1;
      if (n < 1) return; // the post left the board: no "post 0" ask
      composeImage({
        source: "post_card",
        text: formatMessage({ id: "chat.image.create_for_post", defaultMessage: "Create an image for post {n}" }, { n }),
      });
    },
  }), [messages, composeImage, session?.posts, formatMessage]);

  // A post card's Recreate… and Recreate with…: the words go in the composer,
  // never sent — sent unchanged they are that post's Recreate, edited a message the agent
  // reads. A model picked here is the user's for that turn alone: the chat's
  // model chip stays as it was ("Recreate with Grok" left the chat on Grok).
  const composeRecreate = useCallback((postId: string, model?: DropdownOption) => {
    const n = (session?.posts ?? []).findIndex((post) => post.id === postId) + 1;
    if (n < 1) return; // the card left the board
    composeImage({
      text: recreateText(formatMessage, n, model?.name),
      recreate: { postId, ...(model ? { model: { ...model, picked: true } } : {}) },
    });
  }, [composeImage, session?.posts, formatMessage]);

  const [tab, setTab] = useState<StudioWorkTab>("posts");
  const [reveal, setReveal] = useState<string | null>(null);
  // The first post the last turn added: the column shows it unless the user is reading or has scrolled it.
  const [newPost, setNewPost] = useState<string | null>(null);
  const [weekStart, setWeekStart] = useState(() => weekStartOf(new Date()));
  // A receipt, a calendar reply, the week arrows or the first open on the chat's
  // week set it: the Plan keeps it from then on (no jump to the chat's week again).
  const [weekPicked, setWeekPicked] = useState(false);
  // The Plan's view (remembered), day and channel filter: here, as the column and the sheet each mount one copy.
  const [planView, setPlanView] = useState<PlanViewMode>(() => (safeLocalStorage.getItem(STORAGE_KEYS.studioPlanView) === "day" ? "day" : "week"));
  const changePlanView = useCallback((next: PlanViewMode) => {
    setPlanView(next);
    safeLocalStorage.setItem(STORAGE_KEYS.studioPlanView, next);
  }, []);
  const [planDay, setPlanDay] = useState(() => dayStartOf(new Date()));
  const [planChannels, setPlanChannels] = useState<string[]>([]);
  const changeWeekStart = useCallback((next: string) => {
    setWeekStart(next);
    setWeekPicked(true);
    // Today where the week holds it, else its first day.
    setPlanDay(inWeek(dayStartOf(new Date()), next) ? dayStartOf(new Date()) : next);
  }, []);
  const changePlanDay = useCallback((next: string) => {
    setPlanDay(next);
    setWeekStart((shown) => (inWeek(next, shown) ? shown : weekStartOf(new Date(next))));
    setWeekPicked(true);
  }, []);
  const [highlightedId, setHighlightedId] = useState<string | null>(null);
  // Bumped as a receipt opens the Plan on its item: the tab scrolls there once its week is in. 0: nothing to scroll to.
  const [planReveal, setPlanReveal] = useState(0);
  const reveals = useRef(0);
  const [refreshKey, setRefreshKey] = useState(0);
  // Receipts whose Cancel or "Schedule at" was used from here: their button is gone.
  const [cancelled, setCancelled] = useState<ReadonlySet<string>>(new Set());
  // Refusals whose "Schedule at" was used: the time each account was scheduled for.
  const [scheduledAt, setScheduledAt] = useState<ReadonlyMap<string, string>>(new Map());
  const [busy, setBusy] = useState(false);
  // A card's Publish now waits for its dialog: the post and the accounts it names.
  const [publishAsk, setPublishAsk] = useState<{ postId: string; accountIds: string[] } | null>(null);
  // The reply offer whose Send was pressed: its card reads Sending until the turn ends.
  const [sendingReplyOffer, setSendingReplyOffer] = useState<string | null>(null);

  // Read when a reload lands, not when it was asked: a turn may have started meanwhile.
  const processing = useRef(isProcessing);
  useEffect(() => { processing.current = isProcessing; }, [isProcessing]);

  // The card reads where its draft stands from the session's GET (board_view).
  // Never mid-turn, nor from a GET older than the transcript shown (fewer messages).
  const reloadSession = useCallback(async () => {
    if (!sessionId) return;
    try {
      const fresh = await getSession(sessionId);
      setSession((prev) => (!prev || (!processing.current && fresh.messages.length >= prev.messages.length) ? fresh : prev));
    } catch {
      // The next load reads it; the action itself already answered.
    }
  }, [sessionId, setSession]);

  const openPanel = useCallback((next: StudioWorkTab, selector: string | null) => {
    setTab(next);
    setReveal(selector);
    if (postsColumnVisible()) setIsDesktopPanelOpen(true);
    else setPostsSheetOpen(true);
  }, [setIsDesktopPanelOpen, setPostsSheetOpen]);

  const stopShowing = useRef<(() => void) | null>(null);
  useEffect(() => () => stopShowing.current?.(), []);
  /** A post card in view and flashed once (an "Add to post…" landed); `open`: the posts panel opened first (the toast's Show). */
  const showPost = useCallback((postId: string, open: boolean) => {
    const selector = `[data-session-post-id="${CSS.escape(postId)}"]`;
    if (open) openPanel("posts", selector);
    window.setTimeout(() => {
      const card = document.querySelector<HTMLElement>(selector);
      if (!card || card.getBoundingClientRect().width === 0) return;
      stopShowing.current?.();
      stopShowing.current = bringIntoView(() => document.querySelector(selector));
      card.animate?.([{ boxShadow: "0 0 0 3px var(--spot-text)" }, { boxShadow: "0 0 0 0 transparent" }], { duration: 1600, easing: "ease-out" });
    }, open ? 350 : 0);
  }, [openPanel]);

  /** A card a turn changed, brought into view and opened on that account's tab and panel. */
  const focusSetup = useCallback((card: ActionCard) => {
    const focus = card.cardFocus;
    if (!focus || !(session?.posts ?? []).some((post) => post.id === focus.postId)) return;
    showPost(focus.postId, true);
    window.setTimeout(() => requestCardFocus(focus), 400);
  }, [session?.posts, showPost]);

  const openPlanAt = useCallback((at: string | null, itemId: string | null, accounts: readonly string[] = []) => {
    setReceiptAccountIds([...accounts]);
    // Its day, this once: the view the user chose stays theirs.
    if (at) { setWeekStart(weekStartOf(new Date(at))); setPlanDay(dayStartOf(new Date(at))); setWeekPicked(true); setPlanView("day"); }
    setPlanChannels([]); // the item it opens on is never filtered out
    setHighlightedId(itemId);
    reveals.current += 1;
    setPlanReveal(itemId ? reveals.current : 0);
    openPanel("plan", null);
  }, [openPanel]);

  // A calendar view's range ("Your plan for Nov 15 – Nov 21"): the panel's seven
  // days start on its first day, so the reply and the panel name the same days.
  // One day's range opens that Day, a longer one the Week (this once).
  const openPlanRange = useCallback((from: string | null, to: string | null) => {
    if (from) {
      const first = new Date(from);
      setWeekStart(dayStartOf(first)); setPlanDay(dayStartOf(first)); setWeekPicked(true);
      setPlanView(to && new Date(to) <= new Date(first.getFullYear(), first.getMonth(), first.getDate() + 1) ? "day" : "week");
    }
    setReceiptAccountIds([]);
    setHighlightedId(null);
    setPlanReveal(0);
    openPanel("plan", null);
  }, [openPanel]);

  // The turn's end: the week reloads, and a reply that showed the calendar opens
  // the Plan tab. An effect, not a render-time update: opening the panel sets the
  // page's state (another component's), which React refuses during render.
  const lastTurnEnd = useRef(isProcessing);
  // The board as a turn sent from this page began; null for one a load or another tab brought here.
  const boardBefore = useRef<ReadonlySet<string> | null>(null);
  useEffect(() => {
    const ended = lastTurnEnd.current && !isProcessing;
    if (isProcessing && !lastTurnEnd.current) {
      boardBefore.current = pendingMessage && session ? new Set(session.posts.map((post) => post.id)) : null;
    }
    lastTurnEnd.current = isProcessing;
    if (!ended || !session) return;
    setRefreshKey((key) => key + 1);
    setSendingReplyOffer(null);
    const last = session.messages[lastAgentIndex(session.messages)];
    const planCard = last?.cards?.find((card) => card.kind === "plan");
    // A post's accounts, versions or settings changed: its card opens on that account.
    const setupCard = last?.cards?.find((card) => card.kind === "setup_change" && card.cardFocus);
    // The turn's end is a transition of a prop (isProcessing true → false), not an
    // event this hook owns: the effect is where it is seen, once per turn.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (planCard) openPlanRange(planCard.rangeFrom, planCard.rangeTo);
    else if (setupCard) focusSetup(setupCard);
    else {
      // The post the turn acted on in words, where it stands now: the chat's archive
      // (History) for an archived one, its board card for one the turn put on the board, else its
      // plan item. A board card's own placing (Queue, Save) leaves the panel as it is.
      const acted = last?.cards?.find((card) => card.kind === "receipt" && card.preview
        && (!card.sessionPostId || ACTED_IN_WORDS.has(card.action ?? "")));
      const boardId = acted?.sessionPostId && session.posts.some((post) => post.id === acted.sessionPostId)
        ? acted.sessionPostId : null;
      // An unscheduled post is a draft at its old time: its draft item, not the delivery it no longer has.
      const target = acted && acted.action !== "cancelled" ? receiptPlanTarget(acted) : null;
      if (acted?.status === "archived") peekHistory?.();
      else if (boardId && ON_THE_BOARD.has(acted?.action ?? "")) showPost(boardId, true);
      else if (target) openPlanAt(target.at, target.deliveryId, acted?.connectionIds);
      else if (acted?.at && acted.postId) openPlanAt(acted.at, `draft:${acted.postId}`, acted.connectionIds);
      else if (acted?.sessionPostId && session.posts.some((post) => post.id === acted.sessionPostId)) showPost(acted.sessionPostId, true);
      else if (boardBefore.current?.size && tab === "posts" && postsColumnVisible()) {
        // Written below the posts already there, where nothing would show it.
        const added = session.posts.find((post) => !boardBefore.current?.has(post.id));
        if (added) setNewPost(added.id);
      }
    }
  }, [isProcessing, pendingMessage, session, tab, openPlanRange, openPlanAt, showPost, peekHistory, focusSetup]);

  const onOpenReceipt = useCallback((card: ActionCard) => {
    const target = card.action !== "cancelled" ? receiptPlanTarget(card) : null;
    if (card.status === "archived" && openHistory) openHistory();
    else if (card.sessionPostId && ON_THE_BOARD.has(card.action ?? "")) showPost(card.sessionPostId, true);
    else if (target) openPlanAt(target.at, target.deliveryId, card.connectionIds);
    else if ((card.action === "moved" || card.action === "cancelled") && card.at && card.postId) {
      openPlanAt(card.at, `draft:${card.postId}`, card.connectionIds);
    }
    else openPanel("posts", null);
  }, [openPlanAt, openPanel, openHistory, showPost]);

  const onOpenPlan = useCallback((card: ActionCard) => openPlanRange(card.rangeFrom, card.rangeTo), [openPlanRange]);

  const onCancel = useCallback(async (card: ActionCard) => {
    if (busy) return;
    setBusy(true);
    try {
      // One at a time, as Save as draft does (studio_actions._unschedule): the last
      // cancel sees no live delivery left and returns the post to Drafts. Sent at
      // once, each saw the others still queued and the post stayed "scheduled".
      const settled: PromiseSettledResult<Awaited<ReturnType<typeof cancelScheduledPost>>>[] = [];
      // Only what still stands at the receipt's time (read on load); one moved since
      // by another action is that action's receipt's to cancel.
      for (const id of card.standingIds ?? card.scheduledPostIds) {
        settled.push(await cancelScheduledPost(id, { returnToDraft: true }).then(
          (value) => ({ status: "fulfilled" as const, value }),
          (reason: unknown) => ({ status: "rejected" as const, reason }),
        ));
      }
      // A delivery already gone (cancelled before a reload, or deleted elsewhere) is a 404: nothing left to cancel.
      const refused = settled.find((r) => r.status === "rejected" && !(r.reason instanceof ApiError && r.reason.status === 404));
      if (refused?.status === "rejected") throw refused.reason;
      const done = settled.flatMap((r) => (r.status === "fulfilled" ? [r.value] : []));
      setCancelled((prev) => new Set(prev).add(receiptKey(card)));
      toast(done.length === 0
        ? formatMessage({ id: "studio.card.cancel_gone", defaultMessage: "It's no longer scheduled." })
        : done.some((r) => r.outcome === "requested")
          ? formatMessage({ id: "studio.card.cancel_requested", defaultMessage: "It's already publishing — we asked to stop it." })
          : formatMessage({ id: "studio.card.cancelled", defaultMessage: "Cancelled. The post is back in your drafts." }));
    } catch (err) {
      toast.error(apiErrorMessage(err, formatMessage({ id: "studio.card.cancel_failed", defaultMessage: "Couldn't cancel it. It may have gone out already." }), intl));
    } finally {
      setBusy(false);
      setRefreshKey((key) => key + 1);
      void reloadSession();
    }
  }, [busy, formatMessage, intl, reloadSession]);

  const onScheduleAt = useCallback(async (card: ActionCard) => {
    if (busy || !card.postId || !card.nextAllowedAt) return;
    const at = card.nextAllowedAt;
    setBusy(true);
    try {
      await scheduleDeliveries(card.postId, card.connectionIds.map((id) => ({ socialConnectionId: id, scheduledAt: at })));
      setCancelled((prev) => new Set(prev).add(receiptKey(card)));
      // That account's line now says what happened ("Scheduled · Tue 9:30 · X").
      setScheduledAt((prev) => new Map(prev).set(receiptKey(card), at));
      toast(formatMessage({ id: "studio.card.scheduled_at", defaultMessage: "Scheduled for {time}." }, { time: formatSlotTime(at, intl) }));
      openPlanAt(at, null);
    } catch (err) {
      toast.error(apiErrorMessage(err, formatMessage({ id: "studio.card.schedule_failed", defaultMessage: "Couldn't schedule it. Pick another time." }), intl));
    } finally {
      setBusy(false);
      setRefreshKey((key) => key + 1);
      void reloadSession();
    }
  }, [busy, formatMessage, intl, openPlanAt, reloadSession]);

  // A reply card: Send is the click turn that spends its offer; Cancel drops
  // its drafts on the server; a sent card's Cancel takes its queued replies back as a
  // receipt's Cancel does (one per delivery, back to a draft).
  const replyActions = useMemo<ReplyCardActions>(() => ({
    send: (card, replies) => {
      if (!card.offerId) return;
      setSendingReplyOffer(card.offerId);
      handleReplySend(card.offerId, replies, formatMessage(
        { id: "studio.reply_card.send_turn", defaultMessage: "{count, plural, one {Send # reply} other {Send # replies}}" },
        { count: replies.length },
      ));
    },
    dismiss: (card) => {
      if (!card.offerId || !sessionId) return;
      dismissReplyOffer(sessionId, card.offerId).then(setSession).catch((err: unknown) => {
        toast.error(apiErrorMessage(err, formatMessage({ id: "studio.reply_card.dismiss_failed", defaultMessage: "Couldn't cancel it. Try again." }), intl));
      });
    },
    cancelQueued: (card, ids) => {
      void onCancel({ ...card, scheduledPostIds: ids, standingIds: ids });
    },
  }), [handleReplySend, formatMessage, intl, sessionId, setSession, onCancel]);

  // A connector approval card's Approve, Always allow or Deny: a button turn of its own.
  const [decidingConnectorOffer, setDecidingConnectorOffer] = useState<string | null>(null);
  const onConnectorDecision = useCallback((card: ActionCard, decision: ConnectorDecision, label: string) => {
    if (!card.offerId) return;
    setDecidingConnectorOffer(card.offerId);
    handleConnectorDecision(card.offerId, decision, label);
  }, [handleConnectorDecision]);

  // A settings card's Undo: the server restores the setting, the card reads undone.
  const onUndoSetting = useCallback((card: ActionCard) => {
    if (!card.offerId || !sessionId) return;
    undoSettingsChange(sessionId, card.offerId).then(setSession).catch((err: unknown) => {
      toast.error(apiErrorMessage(err, formatMessage({ id: "studio.setting_card.undo_failed", defaultMessage: "Couldn't undo it. Try again." }), intl));
    });
  }, [formatMessage, intl, sessionId, setSession]);

  // A post setup card's Undo: exactly the change that card shows, by its id — never the
  // chat's last change (a hand edit of another post since); the server refuses, with the reason, what it can't.
  const onUndoSetup = useCallback((card: ActionCard) => {
    if (!card.offerId || !sessionId) return;
    undoSetupChange(sessionId, card.offerId).then(setSession).catch((err: unknown) => {
      toast.error(apiErrorMessage(err, formatMessage({ id: "studio.setting_card.undo_failed", defaultMessage: "Couldn't undo it. Try again." }), intl));
    });
  }, [formatMessage, intl, sessionId, setSession]);

  // A chat's video cards: their clicks are REST calls; the session's read shows where each stands.
  const videoActions = useMemo<VideoCardActions | undefined>(() => (sessionId ? {
    sessionId,
    reload: () => { void reloadSession(); },
    deleteVideo: handleDeletePhoto,
    // Edit: the composer set to make it again — what of it is gone or left out said once.
    edit: async (video, catalogue) => {
      const plan = await videoCardEdit(video, catalogue, intl);
      if (!plan) {
        toast.error(formatMessage({ id: "media_edit.video_failed", defaultMessage: "Couldn't open this video's settings. Try again." }));
        return;
      }
      composeImage(plan.fill);
      if (plan.notes.length) toast.info(plan.notes.join(" "));
      analytics.capture("ai_video_opened", {
        source: "chat_edit", target: "chat", surface: "composer",
        photo_prefilled: (plan.fill.photos?.length ?? 0) > 0,
        reference_prefilled: (plan.fill.photos ?? []).some((p) => p.kind === "chat_photo" && p.photo.video),
      });
    },
    compose: composeImage,
  } : undefined), [sessionId, reloadSession, handleDeletePhoto, intl, formatMessage, composeImage]);

  // What a viewer no card opens needs (an attached video's Recreate in 1080p): the chat, its re-read, and
  // the composer, where its Change and a photo put on a background go.
  const viewerVideoActions = useMemo<VideoCardActions | null>(() => (sessionId ? {
    sessionId, reload: () => { void reloadSession(); }, compose: composeImage,
  } : null), [sessionId, reloadSession, composeImage]);

  /** The chat brought to a file's message (the Media tab's Show in chat): a phone's sheet closes first, the file flashes once. */
  const showInChat = useCallback((photoId: string) => {
    const docked = postsColumnVisible();
    if (!docked) setPostsSheetOpen(false);
    window.setTimeout(() => {
      const found = document.querySelector<HTMLElement>(`[data-chat-media-id="${CSS.escape(photoId)}"]`);
      if (!found) {
        toast.info(formatMessage({ id: "studio.media.not_in_chat", defaultMessage: "This file isn't shown in the chat any more." }));
        return;
      }
      found.scrollIntoView({ block: "center", behavior: "smooth" });
      found.animate?.([{ boxShadow: "0 0 0 3px var(--spot-text)" }, { boxShadow: "0 0 0 0 transparent" }], { duration: 1600, delay: 300, easing: "ease-out" });
    }, docked ? 0 : 350);
  }, [setPostsSheetOpen, formatMessage]);

  // The work panel's Media tab: the cards' own actions, the composer, and Delete with one read after.
  const mediaActions = useMemo<StudioMediaActions>(() => ({
    attach: (photos) => composeImage({ photos: photos.map((photo) => ({ kind: "chat_photo" as const, photo })) }),
    showInChat,
    compose: composeImage,
    image: imageActions,
    video: videoActions,
    remove: (photo, options) => deleteChatPhoto(photo.id, options),
    reload: refresh,
  }), [composeImage, showInChat, imageActions, videoActions, refresh]);

  // The newest reply, by the message itself: the transcript renders without the hidden
  // `thought` messages, so an index into this list would point at another reply there.
  const latestMessage = useMemo(() => (messages ? messages[lastAgentIndex(messages)] ?? null : null), [messages]);
  // Offers a click already spent: their status line under the click's reply is the record.
  const spentOffers = useMemo(() => new Set((messages ?? []).flatMap((message) => (message.cards ?? [])
    .flatMap((card) => ((card.kind === "publish_status" || card.kind === "reply_status") && card.offerId ? [card.offerId] : [])))), [messages]);
  const readOnly = !session?.isOwner;
  // The newest offer of each part of a video in parts: its Generate stays live after later replies.
  const liveSeriesOffers = useMemo(() => {
    const newest = new Map<string, string>();
    for (const card of (messages ?? []).flatMap((message) => message.cards ?? [])) {
      const series = card.kind === "video_offer" ? card.video?.series : null;
      if (series && card.offerId) newest.set(`${series.title.toLowerCase()}|${series.part}`, card.offerId);
    }
    return readOnly ? new Set<string>() : new Set(newest.values());
  }, [messages, readOnly]);
  // The owner's delivery outcomes (a non-owner's read): never undefined there, so the lines never poll.
  const publishOutcomes = useMemo(() => session?.publishOutcomes ?? [], [session?.publishOutcomes]);
  const postCountNow = session?.posts.length ?? 0;
  // Board posts going out now: a publish line that finds its deliveries settled re-reads them.
  const goingPosts = useMemo(() => new Set((session?.posts ?? []).flatMap((post) => {
    const placement = post.placement;
    const going = placement?.state === "publishing" || Object.values(placement?.sent ?? {}).includes("publishing");
    return going ? [post.id, post.savedDraftId, post.dbPostId, placement?.postId].filter((id): id is string => !!id) : [];
  })), [session?.posts]);
  // What the posts' own cards published, under the reply each began after.
  const cardPublishes = useMemo(() => boardPublishes(session?.posts ?? [], messages ?? []), [session?.posts, messages]);
  const showBoardPost = useCallback((postId: string) => showPost(postId, true), [showPost]);
  const renderMessageExtras = useCallback((message: ChatMessage) => {
    const started = cardPublishes.get(message);
    const publishLines = started && (
      <BoardPublishLines
        publishes={started}
        accounts={connectors}
        sessionId={sessionId}
        goingPosts={goingPosts}
        outcomes={readOnly ? publishOutcomes : undefined}
        canRetry={!readOnly}
        disabled={readOnly || isProcessing || busy}
        onSettled={reloadSession}
        onOpen={showBoardPost}
      />
    );
    if (!message.cards?.length) return publishLines ?? null;
    return (<>
      <StudioActionCards
        sessionId={sessionId}
        cards={message.cards}
        accounts={connectors}
        latest={message === latestMessage && !readOnly}
        disabled={readOnly || isProcessing || busy}
        cancelled={cancelled}
        scheduledAt={scheduledAt}
        onOpenReceipt={onOpenReceipt}
        onOpenPlan={onOpenPlan}
        onCancel={(card) => { void onCancel(card); }}
        onScheduleAt={(card) => { void onScheduleAt(card); }}
        imageOffers={readOnly ? undefined : imageOffers}
        canRetryPublish={!readOnly}
        spentOffers={spentOffers}
        liveSeriesOffers={liveSeriesOffers}
        imageActions={readOnly ? undefined : imageActions}
        postCount={postCountNow}
        postIds={boardPostIds}
        replyActions={readOnly ? undefined : replyActions}
        sendingReplyOffer={isProcessing ? sendingReplyOffer : null}
        onUndoSetting={readOnly ? undefined : onUndoSetting}
        onConnectorDecision={readOnly ? undefined : onConnectorDecision}
        decidingConnectorOffer={isProcessing ? decidingConnectorOffer : null}
        onUndoSetup={readOnly ? undefined : onUndoSetup}
        onShowSetup={focusSetup}
        onPublishSettled={reloadSession}
        goingPosts={goingPosts}
        videoActions={readOnly ? undefined : videoActions}
        publishOutcomes={readOnly ? publishOutcomes : undefined}
      />
      {publishLines}
    </>);
  }, [
    cardPublishes, showBoardPost,
    sessionId, videoActions,
    connectors, latestMessage, readOnly, isProcessing, busy, cancelled, scheduledAt, onOpenReceipt, onOpenPlan, onCancel, onScheduleAt,
    imageOffers, spentOffers, liveSeriesOffers, imageActions, postCountNow, boardPostIds,
    replyActions, sendingReplyOffer, onUndoSetting, onUndoSetup, focusSetup, reloadSession, goingPosts,
    onConnectorDecision, decidingConnectorOffer, publishOutcomes,
  ]);

  // A board card's placing button, its one primary: its unsaved edits
  // are saved first, then one button turn names the post (queue, publish once the
  // dialog is confirmed, save as draft); "Pick a time…" opens its editor. Placed, it is "Reschedule ▾"
  // (Publish now…, Move to Drafts); a post that went out (or is going) offers no Queue
  // or Publish any more. A card for several accounts acts for its shown version tab's
  // account: one not placed yet reads its own standing and offers the Queue, which then
  // acts on that account alone. Its Publish now is that account's alone always.
  const posts = session?.posts;
  // The time a card's Queue takes is read again (CardQueueButton) once anything may have moved it:
  // a turn ended or the week changed (`refreshKey`), a card placed, a draft moved on the Plan tab.
  const [planEdits, setPlanEdits] = useState(0);
  const placements = useMemo(() => JSON.stringify((posts ?? []).map((post) => [post.id, post.savedDraftId, post.placement])), [posts]);
  const queueReadVersion = `${refreshKey}:${planEdits}:${placements}`;
  // A Plan move or edit: the session reloads and every card's Queue time is read again.
  const planChanged = useCallback(() => { setPlanEdits((count) => count + 1); return reloadSession(); }, [reloadSession]);
  // Save as draft goes once the turn saved the post: the focus then moves to the
  // card's primary beside it, once that is enabled again, never lost to the page.
  const focusQueueAfterSave = useRef<{ id: string; started: boolean } | null>(null);
  useEffect(() => {
    const pending = focusQueueAfterSave.current;
    if (!pending) return;
    if (isProcessing || busy) { pending.started = true; return; }
    const saved = posts?.find((p) => p.id === pending.id);
    const isSaved = !!saved?.savedDraftId || !!saved?.placement;
    // A turn that ended without saving it drops the hand-off: no jump much later.
    if (!isSaved) { if (pending.started || !saved) focusQueueAfterSave.current = null; return; }
    focusQueueAfterSave.current = null;
    // Never from a field the user went on to during the turn.
    requestAnimationFrame(() => {
      const held = document.activeElement;
      if (held && held !== document.body) return;
      document.querySelector<HTMLButtonElement>(`[data-placing-post="${CSS.escape(pending.id)}"] [data-testid=queue-main]`)?.focus();
    });
  }, [posts, isProcessing, busy]);
  const renderPlacing = useCallback((postId: string, actions: SessionPostPlacingActions) => {
    const post = posts?.find((p) => p.id === postId);
    const cardPlacement = post?.placement ?? null;
    // Where the card stands is its status strip's (`SessionPostCard`); the actions are the tab's own.
    const placement = placementFor(cardPlacement, actions.accountId);
    // A card on no account of its own places where it shows: the server resolves the account on the
    // network it was written for as the card does, so only a version tab acting alone names one.
    const scope = actions.accountId && anotherAccountPlaced(cardPlacement, actions.accountId) ? [actions.accountId] : undefined;
    const placing = placingAccountIds(post, scope, chatAccountIds);
    // Queue and Publish now on a network the user may not post to are refused:
    // neither is offered, and a call that comes anyway says why.
    const offNetwork = accountsOffNetwork(placing, connectors);
    // A channel with its posting slots off: Schedule (a picked time), never Queue.
    const slotsOff = !queueOffered(placing, connectors);
    // What holds Queue and Publish now, in the composer's issues list: the card's, for the
    // accounts this Queue acts on. No account at all: nowhere to queue or publish — Save as draft still works.
    const noChannel: NonNullable<SessionPostPlacingActions["issues"]>[number] = { key: "accounts:none", message: formatMessage({ id: "studio.work.pick_account", defaultMessage: "Pick a channel" }), accountId: null };
    const issues = placing.length === 0
      ? [actions.issues?.find((issue) => issue.key === noChannel.key) ?? noChannel]
      : (actions.issues ?? []).filter((issue) => (issue.accountId ? placing.includes(issue.accountId) : issue.key !== noChannel.key));
    // A reconnect is listed but shuts nothing: its click says so with the way to fix it (`place`), as before.
    const holding = issues.filter((issue) => !issue.reconnect);
    const blocked = holding.length === 0 ? null : holding.length === 1
      ? holding[0].message
      : formatMessage({ id: "composer.issues.count", defaultMessage: "{count, plural, one {# issue} other {# issues}}" }, { count: holding.length });
    const unavailable = offNetwork.length > 0
      ? formatMessage(
          { id: "studio.work.network_not_available", defaultMessage: "{network} isn't available to your account yet" },
          { network: networkDisplayName(offNetwork[0].platform) },
        )
      : null;
    // Publish now on an account's version tab is for that account alone, whatever the card's others are (their
    // reconnect never holds it); on All, for every one. Queue there still takes the whole card until one is placed.
    const publishing = actions.accountId && placing.includes(actions.accountId) ? [actions.accountId] : placing;
    const place = async (intent: "queue_post" | "offer_publish" | "save_post", label: string) => {
      if (intent !== "save_post" && unavailable) {
        toast.error(unavailable);
        return;
      }
      // Queue and Publish now on an account that needs reconnecting would only be
      // refused by the agent: say so here, with the way to fix it, and send nothing.
      if (intent !== "save_post") {
        const dead = accountsNeedingReconnect(intent === "offer_publish" ? publishing : placing, connectors);
        if (dead.length > 0) {
          const values = {
            count: dead.length,
            platform: platformName(dead[0].platform),
            handle: accountHandle(dead[0]),
            accounts: intl.formatList(dead.map((c) => `${platformName(c.platform)} ${accountHandle(c)}`), { type: "conjunction" }),
          };
          showReconnectToast(intent === "queue_post"
            ? formatMessage({
                id: "studio.work.reconnect_to_queue",
                defaultMessage: "{count, plural, one {Your {platform} channel {handle} needs} other {Your channels {accounts} need}} to be reconnected before I can schedule this post.",
              }, values)
            : formatMessage({
                id: "studio.work.reconnect_to_publish",
                defaultMessage: "{count, plural, one {Your {platform} channel {handle} needs} other {Your channels {accounts} need}} to be reconnected before you can publish.",
              }, values), formatMessage,
            // One account: its own flow, here; several: Channels.
            dead.length === 1 ? { platform: dead[0].platform, authVariant: dead[0].auth_variant, connectionId: dead[0].id } : null);
          return;
        }
      }
      if (!(await actions.flush())) return;
      if (intent === "offer_publish") setPublishAsk({ postId, accountIds: publishing });
      else handlePlacePost(intent, postId, label, scope);
    };
    // Failed: only its Retry, as the posts list card's — a Queue would
    // send a second copy; partly out (a thread that failed after part 1), it resumes the rest.
    const failed = placement?.state === "failed" && !actions.sending;
    const sent = actions.sending || failed || placement?.state === "published" || placement?.state === "publishing";
    const queued = placement?.state === "queued" || placement?.state === "scheduled";
    return (
      <span data-placing-post={postId} className="ml-auto flex min-w-0 max-w-full flex-wrap items-center justify-end gap-x-2 gap-y-1.5">
        {failed && (
          <PlacementRetry
            postId={placement.postId}
            partial={!!placement.partial}
            disabled={isProcessing || busy}
            onRetried={() => void reloadSession()}
            onFallback={actions.pickTime}
          />
        )}
        {!sent && unavailable && (
          <span className="text-xs text-dim" data-testid="placing-network-unavailable">{unavailable}</span>
        )}
        {!sent && !unavailable && !queued && issues.length > 0 && (
          <IssuesBadge
            issues={issues}
            testId="placing"
            className="h-8 pointer-coarse:h-11"
            onIssue={(key) => actions.onIssue?.(key)}
            onReconnect={(key) => actions.onReconnect?.(key)}
          />
        )}
        {!sent && !unavailable && (
          <CardQueueButton
            sessionId={sessionId}
            postId={postId}
            accountIds={placing}
            accounts={connectors}
            version={queueReadVersion}
            active={!isProcessing}
            queued={queued}
            slotsOff={slotsOff}
            disabled={isProcessing || busy || (!queued && !!blocked)}
            disabledReason={isProcessing ? formatMessage({ id: "chat.attach.wait_for_agent", defaultMessage: "Available when the agent finishes" }) : queued ? null : blocked}
            onQueue={() => void place("queue_post", formatMessage({ id: "studio.work.queue", defaultMessage: "Queue" }))}
            onPickTime={actions.pickTime}
            onPublishNow={() => void place("offer_publish", formatMessage({ id: "studio.work.publish_now_message", defaultMessage: "Publish now" }))}
            onSaveDraft={queued ? () => void place("save_post", formatMessage({ id: "calendar.post_actions.move_to_drafts", defaultMessage: "Move to Drafts" })) : undefined}
            saveDraftIcon={<ArrowLeft className="size-4" />}
          />
        )}
      </span>
    );
    // `networks`: the catalog the availability reads.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [posts, connectors, chatAccountIds, isProcessing, busy, handlePlacePost, formatMessage, intl, reloadSession, networks, sessionId, queueReadVersion]);

  // The card's Publish now, confirmed here with every account it goes out to named; the turn it sends publishes to those, never to others.
  const asked = publishAsk && posts?.find((post) => post.id === publishAsk.postId);
  const publishDialog = (
    <DeliveryPlanConfirmDialog
      open={!!asked}
      busy={!!isProcessing || busy}
      immediateTargets={asked ? publishAsk.accountIds.flatMap((id) => {
        const account = connectors.find((connector) => connector.id === id);
        const queued = asked.placement?.state === "queued" || asked.placement?.state === "scheduled";
        return account ? [{
          id,
          platform: account.platform,
          username: account.platform_username ?? null,
          name: account.platform_display_name,
          parts: accountParts(asked, id),
          branded: isBranded(asked.perConnectionSettings?.[id]?.networkSettings ?? {}),
          replacesSchedule: queued && !!asked.placement?.connectionIds.includes(id),
        }] : [];
      }) : []}
      onOpenChange={(open) => { if (!open) setPublishAsk(null); }}
      onConfirm={() => {
        if (!publishAsk) return;
        setPublishAsk(null);
        handlePlacePost("offer_publish", publishAsk.postId, formatMessage({ id: "studio.work.publish_now_message", defaultMessage: "Publish now" }), publishAsk.accountIds);
      }}
    />
  );

  // Not saved yet: it is no draft until the user says so — the card's top icon between
  // Open in editor and Delete, shown while the card has no placement and no saved draft.
  const saveDraft = useCallback(async (postId: string, flush: () => Promise<boolean>) => {
    if (isProcessing || busy) return;
    // It goes once the turn saved the post: the focus then lands on the card's primary.
    focusQueueAfterSave.current = { id: postId, started: false };
    if (await flush()) handlePlacePost("save_post", postId, formatMessage({ id: "studio.work.save_draft", defaultMessage: "Save as draft" }));
  }, [isProcessing, busy, handlePlacePost, formatMessage]);

  // The Posts tab clicked on an empty board: it shows why the board is empty (workColumn, B04).
  const [emptyPostsAsked, setEmptyPostsAsked] = useState(false);
  const postCount = posts?.length ?? 0;
  const changeTab = useCallback((next: StudioWorkTab) => {
    setTab(next);
    setReveal(null);
    setPlanReveal(0);
    setEmptyPostsAsked(next === "posts" && postCount === 0);
  }, [postCount]);

  const refreshPlan = useCallback(() => setRefreshKey((key) => key + 1), []);
  // A post made or scheduled from a free slot: the week, the board and the receipts read it.
  const planSlotUsed = useCallback(() => { refreshPlan(); void planChanged(); }, [refreshPlan, planChanged]);

  return {
    tab, changeTab, emptyPostsAsked, reveal, newPost, weekStart, changeWeekStart, weekPicked, planView, changePlanView, planDay, changePlanDay, planChannels, setPlanChannels, highlightedId, planReveal, refreshKey,
    refreshPlan, planSlotUsed,
    /** A Plan move or edit landed: the board's placements and the receipts read it. */
    refreshSession: planChanged,
    renderMessageExtras,
    /** A card's Publish now confirm, naming its accounts; none in a read-only view. */
    publishDialog: readOnly ? null : publishDialog,
    renderPlacing: readOnly || connectors.length === 0 ? undefined : renderPlacing,
    /** A card not saved yet: its top Save as draft (none where it has no placing button). */
    saveDraft: readOnly || connectors.length === 0 ? undefined : saveDraft,
    /** The composer's image settings; none in a read-only view. */
    imageSettings: readOnly ? undefined : imageSettings,
    /** The post cards' way into it; none in a read-only view. */
    postImageActions: readOnly ? null : postImageActions,
    /** The chat's video actions for a viewer no card opens (an attached video's Recreate in 1080p and Change, a photo's background); none read-only. */
    videoActions: readOnly ? null : viewerVideoActions,
    /** A post card brought into view and flashed ("Add to post…"). */
    showPost,
    /** The Plan's accounts: the composer's, and those of the post a receipt opened it on. */
    planAccountIds,
    /** A post card's Recreate… (with a model: Recreate with…): its words into the composer. */
    composeRecreate,
    /** The Media tab's actions; none in a read-only view. */
    mediaActions: readOnly ? undefined : mediaActions,
  };
}

export type StudioWorkPanelController = ReturnType<typeof useStudioWorkPanel>;
