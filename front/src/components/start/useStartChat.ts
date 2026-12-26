"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import productAnalytics from "@/lib/analytics";
import { useIntl } from "react-intl";

import { knownFreeImageTurn } from "@/components/media/useAiImageForm";
import type { AiImageSource } from "@/components/media/aiImageAnalytics";
import type { ChatInputOptions } from "@/components/chat/ChatInput";
import { useChatAttachments } from "@/components/chat/attachments/useChatAttachments";
import { askOver } from "@/components/chat/attachments/usePostHandoff";
import { isMessageRefusal, messageRefusalText } from "@/components/chat/chatSendError";
import { useComposerImageSettings } from "@/components/chat/imageMode/useComposerImageSettings";
import { useAuth } from "@/hooks/useAuth";
import { useChatInputState } from "@/hooks/useChatInputState";
import { autoPickConnectionId } from "@/lib/connectorStatus";
import { refusalText } from "@/lib/apiErrorText";
import { ApiError } from "@/services/api";
import { isEmailNotVerified } from "@/services/apiError";
import { CONNECTORS_CHANGED_EVENT, listConnectors } from "@/services/connectors";
import { ensureNetworksLoaded } from "@/contexts/NetworksContext";
import { isAvailableNetwork } from "@/lib/networkLimits";
import { extractLimitDetail } from "@/lib/limitErrors";
import { createSession, getUserActiveTasks } from "@/services/sessions";
import { setPendingTurn } from "@/hooks/chat/pendingTurn";
import type { ConnectorResponse } from "@/types/connector";
import type { SharedSource } from "@/types/session";

import { useStartOutOfCredits } from "./StartNotices";

/** Why a start was refused, as `start_send_failed` reports it: a fixed code, never the message or the error's words. */
type StartFailReason = "out_of_credits" | "email_not_verified" | "concurrency" | "limit" | "error";

/** The reason the server's answer names, from its status and codes alone. */
function startFailReason(err: unknown): StartFailReason {
  if (isEmailNotVerified(err)) return "email_not_verified";
  const limit = extractLimitDetail(err);
  if (limit) return limit.code === "credit_limit" ? "out_of_credits" : "limit";
  // A 429 with no code is the account's ceiling of chats; `isMessageRefusal` a message over one of its own limits.
  return err instanceof ApiError && (err.status === 429 || isMessageRefusal(err)) ? "limit" : "error";
}

/** The longest a send made before the accounts answered waits for them. */
export const ACCOUNTS_WAIT_MS = 8_000;

/** What a started chat hands its host: the new chat's id, the send and its trimmed text. */
export interface StartedChat {
  id: string;
  options: ChatInputOptions;
  text: string;
}

interface StartChatHooks<P> {
  /** Where the composer's image settings are, for `ai_image_opened` (`useComposerImageSettings`). */
  imageSource: AiImageSource;
  /** The composer takes the user's saved posts (Home's; not the image and video windows). */
  takesPosts?: boolean;
  /** The source the first turn reads (a page, a selection, the user's post), read at the start. */
  sharedSource?: () => SharedSource | undefined;
  /** `post_session_created`'s host fields (`entry_from`, `starter_used`…), read at the start. */
  analytics?: () => Record<string, unknown>;
  /** Run in the Send click itself, before anything is awaited (a tab opened there is not a blocked popup). */
  prepare?: () => P;
  /** The chat exists and its first turn waits (`setPendingTurn`): the host opens it. */
  onStarted: (started: StartedChat, prepared: P | undefined) => void;
  /** The start stopped before the chat opened: the host undoes what `prepare` did. */
  onFailed?: (prepared: P | undefined) => void;
}

/**
 * Starting a new agent chat from a composer — Home's (`useStartComposer`) and the Create image / Create video
 * window's (`useCreateInChat`, "…"): the
 * composer's state, accounts, photos and image settings; a send's gates (0 credits, an unverified email, the
 * accounts not yet answered, the chats running at once), the chat, its first turn handed over in
 * `pending_message_<id>`, and the inline error with the words and photos back when it stops.
 */
export function useStartChat<P = void>({ imageSource, takesPosts = false, sharedSource, analytics, prepare, onStarted, onFailed }: StartChatHooks<P>) {
  const intl = useIntl();
  const { formatMessage } = intl;
  const { user, refreshUser } = useAuth();

  // null until /api/accounts answers: the composer restores the stored account
  // only once it can check the id is one of these.
  const [connectors, setConnectors] = useState<ConnectorResponse[] | null>(null);
  // With nothing stored or chosen, the composer writes for the first usable account.
  const chatInputState = useChatInputState({
    connectionIds: connectors?.map((c) => c.id) ?? null,
    autoConnectionId: autoPickConnectionId(connectors),
  });
  const { setMessage } = chatInputState.actions;
  // The composer's photos: handed to the new chat with its first message. A read-only
  // account sees the attach tile disabled (ChatInput), as in a chat — never no attach tile.
  const attachments = useChatAttachments({ enabled: true, videos: true, documents: true, posts: takesPosts });
  // /api/accounts, /api/images/models and /api/sessions/active-task need a verified
  // email: an unverified user would only get a 401.
  const isVerified = user?.is_email_verified === true;
  // The image settings: the first message carries them.
  const imageSettings = useComposerImageSettings({ source: imageSource, enabled: isVerified });
  // At 0 credits a send would only open a chat that says so: Send waits, the text stays,
  // and the notice above the composer offers the top-up (never on a local subscription model).
  const outOfCredits = useStartOutOfCredits(chatInputState.state.selectedModel?.slug);
  const sendBlockedReason = outOfCredits
    ? formatMessage({
        id: "start.composer.out_of_credits",
        defaultMessage: "A chat needs credits",
      })
    : null;
  const [isCreating, setIsCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Synchronous twin of `isCreating`. The state flag only reaches the button
  // a render later, and submit awaits before it creates anything, so a double
  // click (or Enter twice) got two calls through the gap — prod showed pairs
  // of empty sessions created a second apart from one click.
  const isCreatingRef = useRef(false);

  // The accounts answered (or failed): until then the composer has not resolved the
  // account it writes for, and a send waits for it.
  const [accountsSettled, setAccountsSettled] = useState(false);
  // A send made before that, waiting to start with the resolved account.
  const queuedStartRef = useRef<{ options: ChatInputOptions; prepared: P | undefined } | null>(null);

  const loadConnectors = useCallback(() => {
    // The catalog first: an account on a network the user may not use (a preview
    // network after their access ended) is neither listed nor written for — a
    // stored choice of it falls back to the next account.
    Promise.all([listConnectors(), ensureNetworksLoaded().catch(() => {})])
      .then(([res]) => setConnectors(res.connectors.filter((c) => isAvailableNetwork(c.platform))))
      .catch(() => {})
      .finally(() => setAccountsSettled(true));
  }, []);
  useEffect(() => {
    if (!isVerified) return;
    loadConnectors();
    // An account reconnected here (a Reconnect over the chat): its mark clears.
    window.addEventListener(CONNECTORS_CHANGED_EVENT, loadConnectors);
    return () => window.removeEventListener(CONNECTORS_CHANGED_EVENT, loadConnectors);
  }, [isVerified, loadConnectors]);

  /**
   * A start that stopped before navigating: the inline error, the latch
   * released, and the user's text and photos back in the composer (ChatInput
   * took them before calling us), over any words put there since. Never thrown back to ChatInput — its catch
   * adds a generic English toast on top of the inline error.
   */
  const failStart = (options: ChatInputOptions, why: string, reason: StartFailReason, prepared: P | undefined) => {
    productAnalytics.capture("start_send_failed", { reason });
    setError(why);
    isCreatingRef.current = false;
    setIsCreating(false);
    setMessage((typed) => askOver(options.message, typed));
    attachments.restore(options.photos ?? []);
    attachments.posts.restore(options.attachedPosts ?? []);
    onFailed?.(prepared);
  };

  /** What a failed start says: the verify-email line for an unverified account, else the API's detail or `fallback`. */
  const startErrorText = (err: unknown, fallback: string) => {
    if (err === null || isEmailNotVerified(err)) {
      // The attention strip carries the resend button; refresh so it shows even
      // if this page's copy of the user still reads verified.
      refreshUser().catch(() => {});
      return formatMessage({
        id: "start.composer.email_not_verified",
        defaultMessage: "Verify your email to start a chat. Use Resend above to get a new link.",
      });
    }
    const refusal = messageRefusalText(err, formatMessage);
    if (refusal) return refusal;
    // A plan limit: its dialog explains it; the line beside it only names it.
    if (extractLimitDetail(err)) return formatMessage({ id: "billing.limit.title_reached", defaultMessage: "Limit reached" });
    // A structured detail is JSON, never words for a person, and a server error's (5xx)
    // detail is not meant for one either: the fallback then.
    return err instanceof ApiError && !err.detailData && err.status < 500 ? refusalText(err, intl, err.detail, fallback) : fallback;
  };

  const submit = async (options: ChatInputOptions) => {
    if (isCreatingRef.current) return;
    const text = options.message.trim();
    const photos = options.photos ?? [];
    if (!text && photos.length === 0) return;
    // ChatInput holds the send at 0 credits; a send that got here anyway keeps its text.
    if (outOfCredits && !knownFreeImageTurn(imageSettings.models, options.imageTurn, options.imagePricing)) {
      failStart(options, sendBlockedReason ?? "", "out_of_credits", undefined);
      return;
    }
    // Unverified, every call below answers 401: say so without asking.
    if (!isVerified) {
      failStart(options, startErrorText(null, ""), "email_not_verified", undefined);
      return;
    }

    isCreatingRef.current = true;
    setIsCreating(true);
    setError(null);
    const prepared = prepare?.();

    // Sent right after the page loaded, before the accounts answered: the composer
    // has no account yet, and the chat would start with none ("tell me where it
    // goes") for a user who has one. The send waits, latched, and starts with the
    // account the composer resolves (the stored one, else the first usable one).
    if (!accountsSettled) {
      const queued = { options, prepared };
      queuedStartRef.current = queued;
      // Accounts that never answer hold it no longer than this: it starts as it was sent.
      window.setTimeout(() => {
        if (queuedStartRef.current !== queued) return;
        queuedStartRef.current = null;
        void startRef.current(queued.options, queued.prepared);
      }, ACCOUNTS_WAIT_MS);
      return;
    }
    await start(options, prepared);
  };

  /** The start itself, latched by `submit`: the concurrency check, the chat, its first turn. */
  const start = async (options: ChatInputOptions, prepared: P | undefined) => {
    // A shared source goes as its own field: the server adds it to what the model reads, as
    // untrusted data, and the chat shows it under these words.
    const source = sharedSource?.();
    const text = options.message.trim();
    const photos = options.photos ?? [];

    // Pre-check the concurrency cap BEFORE creating a session so we don't
    // leave an orphan empty session behind when the user is at the limit.
    let active: Awaited<ReturnType<typeof getUserActiveTasks>> | null = null;
    try {
      active = await getUserActiveTasks();
    } catch (err) {
      // An unverified account is refused here (401) and would be again at
      // create: stop now. Any other blip falls through; the backend's 409
      // guard at /messages catches the cap (the orphan session is the trade-off).
      if (isEmailNotVerified(err)) {
        failStart(options, startErrorText(err, ""), "email_not_verified", prepared);
        return;
      }
    }
    if (active && active.sessions.length >= active.limit) {
      failStart(
        options,
        formatMessage(
          {
            id: "start.composer.concurrency_limit",
            defaultMessage: "Limit of {limit} chats running at once reached. Please wait for one to finish.",
          },
          { limit: active.limit },
        ),
        "concurrency",
        prepared,
      );
      return;
    }

    try {
      const { id } = await createSession({
        message: text,
        // The first turn reads its link (a page) or its text (a selection, a post) from it.
        capture: source,
        mode: options.mode ?? undefined,
        postType: options.postType ?? undefined,
        charLimit: options.charLimit ?? undefined,
        model: options.model ?? undefined,
        languages: options.languages.length > 0 ? options.languages : undefined,
        socialConnectionId: options.socialConnectionId,
        socialConnectionIds: options.socialConnectionIds,
        studioSource: "agent",
        // The chat's first turn applies them (the server keeps them for it).
        skillIds: options.skills?.map((s) => s.id),
      });
      productAnalytics.capture("post_session_created", {
        mode: options.mode?.slug ?? null,
        post_type: options.postType ?? null,
        has_social_connection: !!options.socialConnectionId,
        account_count: options.socialConnectionIds?.length ?? (options.socialConnectionId ? 1 : 0),
        model: options.model ?? null,
        studio_mode: "agent",
        photo_count: photos.filter((photo) => !photo.document).length,
        document_count: photos.filter((photo) => photo.document).length,
        post_count: options.attachedPosts?.length ?? 0,
        skill_count: options.skills?.length ?? 0,
        element_count: options.elementItems?.length ?? 0,
        capture_kind: source?.kind ?? null,
        ...analytics?.(),
      });
      // The chat page sends it first, with the image and video settings it was sent with.
      setPendingTurn(id, text, photos, options.imageDefaults, source, {
        skills: options.skills?.map((s) => s.slug) ?? [],
        elements: options.elementItems?.map((item) => item.slug) ?? [],
      }, options.imageTurn, options.videoDefaults, options.attachedPosts);
      // Stays latched: the host navigates away, and a second click must not race the route change.
      onStarted({ id, options, text }, prepared);
    } catch (err) {
      failStart(
        options,
        startErrorText(
          err,
          formatMessage({
            id: "start.composer.failed",
            defaultMessage: "Couldn’t start this chat. Please try again.",
          }),
        ),
        startFailReason(err),
        prepared,
      );
    }
  };

  // The waiting send starts once the accounts settled, with the account resolved from
  // them (useChatInputState resolves it in the render that receives them).
  const startRef = useRef(start);
  useEffect(() => {
    startRef.current = start;
  });
  const { selectedConnectionId, selectedConnectionIds } = chatInputState.state;
  useEffect(() => {
    const queued = queuedStartRef.current;
    if (!queued || !accountsSettled) return;
    queuedStartRef.current = null;
    void startRef.current({
      ...queued.options,
      socialConnectionId: selectedConnectionId ?? undefined,
      socialConnectionIds: selectedConnectionIds,
    }, queued.prepared);
  }, [accountsSettled, selectedConnectionId, selectedConnectionIds]);

  /** Release the latch after a start the host chose not to navigate from (a blocked new tab). */
  const release = useCallback(() => {
    isCreatingRef.current = false;
    setIsCreating(false);
  }, []);

  return {
    chatInputState,
    attachments,
    connectors,
    isCreating,
    /** Why Send waits (0 credits), or null. */
    sendBlockedReason,
    error,
    setError,
    submit,
    release,
    /** The image settings the first message carries. */
    imageSettings,
    isVerified,
  };
}
