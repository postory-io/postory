"use client";

import { ArrowDown, Loader2 } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useImperativeHandle, useMemo, useState } from "react";
import type { Dispatch, ReactNode, Ref, SetStateAction } from "react";
import { FormattedMessage, useIntl } from "react-intl";

import { type ChatInputOptions } from "@/components/chat/ChatInput";
import { ChatInputArea } from "@/components/chat/ChatInputArea";
import { selectionNumbers } from "@/components/chat/boardSelection";
import { useChatAttachments } from "@/components/chat/attachments/useChatAttachments";
import { askOver, usePostHandoff } from "@/components/chat/attachments/usePostHandoff";
import { ComposerChatFilesContext, chatFilesOf } from "@/components/chat/composer/composerChatFiles";
import type { ComposerImageSettings } from "@/components/chat/imageMode/useComposerImageSettings";
import { MessageList, type MessageListProps, type PendingMessage } from "@/components/chat/MessageList";
import { createMediaRefResolver } from "@/components/chat/mediaRefResolver";
import { UnsentMessageNotice } from "@/components/chat/session/UnsentMessageNotice";
import { CaptureSource } from "@/components/start/capture/CaptureSource";
import { SharedSourceBlock } from "@/components/chat/SharedSourceBlock";
import { START_PATH } from "@/components/studio/agentRoutes";
import type { TipScope } from "@/components/chat/tips/tipDefinitions";
import { Button } from "@/components/ui/button";
import { useScrollManager } from "@/hooks/chat/useScrollManager";
import { getToolSource, getToolWidget } from "@/services/sessionToolSources";
import { getChatDocumentText } from "@/services/chatAttachments";
import { resolveMediaRefs, saveMediaRef } from "@/services/sessionMediaRefs";
import { OthersChatBack, OthersChatBar, OthersChatSubtitle } from "@/edition/foreignAccess";
import { useAuth } from "@/hooks/useAuth";
import { useReferenceData } from "@/hooks/useReferenceData";
import { useToolConnections } from "@/hooks/useToolConnections";
import { readUnsent, unsentKey } from "@/lib/unsentDraft";
import type { ChatInputStateResult } from "@/hooks/useChatInputState";
import type { ConnectorResponse } from "@/types/connector";
import type { SessionDetail, SessionPost } from "@/types/session";

const NO_SELECTION: readonly string[] = [];

function focusComposer(): void {
  window.requestAnimationFrame(() => document.querySelector<HTMLTextAreaElement>("[data-testid=chat-composer]")?.focus());
}

export interface ChatSessionViewProps {
  session: SessionDetail;
  /** Shown in the header's first line. */
  title: string;
  /** Shown under the title. Another user's chat (read-only) gets its own line instead. */
  subtitle?: string;
  /** Header controls on the right (posts-panel toggles, tabs, …). */
  headerActions?: ReactNode;
  /** Phones only: drawn before the title (the app menu) — the header then
   *  stays one row instead of wrapping the title onto its own line. */
  mobileLead?: ReactNode;
  /** Rendered directly under the transcript, inside the scroll area. */
  belowMessages?: ReactNode;
  /** Drawn under each assistant reply (MessageList's `renderMessageExtras`). */
  renderMessageExtras?: MessageListProps["renderMessageExtras"];
  /** The photo viewer's Delete (MessageList's `onDeletePhoto`); omitted in a read-only view. */
  onDeletePhoto?: MessageListProps["onDeletePhoto"];
  /** Replaces the default composer (the Studio's account stack + format pill one). */
  composer?: ReactNode;
  /**
   * Composer placeholder for a surface that is not about posts. Omitted keeps
   * the posts/assist wording `ChatInputArea` computes for itself.
   */
  composerPlaceholder?: string;
  /** The composer's image settings (the Studio chat's); omitted, no image icon. */
  imageSettings?: ComposerImageSettings;

  chatInputState: ChatInputStateResult;
  chatMessage: string;
  setChatMessage: Dispatch<SetStateAction<string>>;
  onSubmit: (options: ChatInputOptions) => void | boolean | Promise<void | boolean>;
  onStop: () => void;
  /** Stop was pressed and the turn is still closing. */
  isStopping?: boolean;
  onRetry: () => void;
  /** The failed bubble's Edit: removes it and returns its words and photos (useChatSession's `discardFailed`). */
  onDiscardFailed?: () => PendingMessage | null;
  /** Set here: puts a failed message another turn took the place of back in the composer (useChatSession's `onFailedDisplaced`). */
  putBackFailedRef?: Ref<(failed: PendingMessage) => void>;
  isProcessing: boolean;
  /** The turn waits in the queue, not started: the transcript says it waits. */
  isQueued?: boolean;
  pendingMessage: PendingMessage | null;
  connectors?: ConnectorResponse[];

  /** The ticked posts' badge above the composer (`boardSelection`). Omitted on surfaces without posts. */
  selectedPostIds?: readonly string[];
  posts?: SessionPost[];
  onClearSelection?: () => void;
}

/**
 * The chat column: header, transcript, composer.
 *
 * Everything post-specific — the posts panel, publish, drafts, history — is passed in
 * as `headerActions` / `belowMessages` or rendered by the page around this component.
 */
export function ChatSessionView({
  session,
  title,
  subtitle,
  headerActions,
  mobileLead,
  belowMessages,
  renderMessageExtras,
  onDeletePhoto,
  composer: composerOverride,
  composerPlaceholder,
  imageSettings,
  chatInputState,
  chatMessage,
  setChatMessage,
  onSubmit,
  onStop,
  isStopping = false,
  onRetry,
  onDiscardFailed,
  putBackFailedRef,
  isProcessing,
  isQueued = false,
  pendingMessage,
  connectors,
  selectedPostIds = NO_SELECTION,
  posts,
  onClearSelection,
}: ChatSessionViewProps) {
  const { scrollAreaRef, contentRef, composerRef, handleScroll, scrollToBottom, jumpToBottom, following, newBelow } = useScrollManager();
  const { formatMessage } = useIntl();
  const [hasInitiallyScrolled, setHasInitiallyScrolled] = useState(false);

  const isReadOnly = !session.isOwner;
  const { user } = useAuth();
  const userId = user?.id;
  const unsent = useMemo(() => ({ key: unsentKey(userId, { sessionId: session.id }) }), [userId, session.id]);
  // The chat's numbered files and its next number: the composer's tiles and its `@` menu.
  const chatFiles = useMemo(
    () => ({ nextN: session.nextAttachmentN ?? null, files: chatFilesOf(session.messages) }),
    [session.nextAttachmentN, session.messages],
  );
  // A tool chip opens to what its call brought in: the owner's chat only (the route answers no one else).
  const loadToolSource = useCallback((callId: string) => getToolSource(session.id, callId), [session.id]);
  const loadToolWidget = useCallback((callId: string) => getToolWidget(session.id, callId), [session.id]);
  // A reply's media refs resolve against this chat's connector files and the user's library (the owner only).
  const mediaRefs = useMemo(
    () => (isReadOnly ? undefined : createMediaRefResolver((refs) => resolveMediaRefs(session.id, refs), (ref) => saveMediaRef(session.id, ref))),
    [session.id, isReadOnly],
  );
  // The user's connectors' `@slug`s, drawn in colour in their messages: the owner's chat that takes them.
  const { connections: toolConnections } = useToolConnections({ enabled: !isReadOnly && session.toolConnectorsAvailable === true });
  const connectorSlugs = useMemo(
    () => (toolConnections.length ? new Set(toolConnections.map((c) => c.chat_slug.toLowerCase())) : undefined),
    [toolConnections],
  );
  const messageCount = session.messages.length;
  // A page or selection shared from Chrome with a first message that never ran: the
  // chat's first send carries it, so the composer shows it once the words are put back
  // and the waiting bubble shows it under them.
  const unsentCapture = messageCount === 0 ? session.unsentCapture ?? null : null;
  const [sourcePutBack, setSourcePutBack] = useState(false);
  // The send's own session read already has the turn reading it (no longer unsent):
  // the waiting bubble keeps the one the chat showed.
  const [sentCapture, setSentCapture] = useState(unsentCapture);
  if (unsentCapture && unsentCapture !== sentCapture) setSentCapture(unsentCapture);
  const shownPending = useMemo(
    () => (pendingMessage && sentCapture && messageCount === 0 && !pendingMessage.capture
      ? { ...pendingMessage, capture: sentCapture } : pendingMessage),
    [pendingMessage, sentCapture, messageCount],
  );
  const composerHeader = sourcePutBack && unsentCapture && !pendingMessage ? (
    unsentCapture.kind === "post"
      // The user's post a Create image / Create video sent: shown as its bubble shows it.
      ? <div className="px-3"><SharedSourceBlock source={unsentCapture} /></div>
      : <CaptureSource compact capture={{ ...unsentCapture, kind: unsentCapture.kind, host: hostOf(unsentCapture.url) }} />
  ) : undefined;

  // The composer's photos live here so the failed bubble's Edit can put its photos
  // back with its words (a failed send leaves both in the bubble, never in the composer).
  const attachments = useChatAttachments({ enabled: true, videos: true, documents: true, posts: true });
  const { restore: restorePhotos, posts: attachedPosts } = attachments;
  const { restore: restorePosts } = attachedPosts;
  const putBackFailed = useCallback((failed: PendingMessage) => {
    // Words typed meanwhile stay, under the bubble's; read as they are then (a send may be emptying the box).
    setChatMessage((typed) => askOver(failed.content, typed));
    if (failed.photos?.length) restorePhotos(failed.photos);
    if (failed.attachedPosts?.length) restorePosts(failed.attachedPosts);
  }, [setChatMessage, restorePhotos, restorePosts]);
  useImperativeHandle(putBackFailedRef, () => putBackFailed, [putBackFailed]);
  const editFailedTurn = useCallback(() => {
    const failed = onDiscardFailed?.();
    if (!failed) return;
    putBackFailed(failed);
    focusComposer();
  }, [onDiscardFailed, putBackFailed]);
  // A saved post's Open in chat: the post in the strip and its ask, if any, over what was typed here.
  usePostHandoff(isReadOnly ? null : session.id, attachedPosts, (ask) => {
    const typed = chatMessage || (unsent.key && readUnsent(unsent.key)) || "";
    setChatMessage(askOver(ask, typed));
    focusComposer();
  });

  // Build model names map for MessageList tool call labels
  const { data: refs } = useReferenceData();
  const modelNames = useMemo<Record<string, string>>(() => {
    const map: Record<string, string> = {};
    for (const m of refs?.aiModels ?? []) {
      map[m.slug.replace(/-/g, "_")] = m.name;
    }
    return map;
  }, [refs?.aiModels]);

  // What the tip engine needs to pick a tip that fits this chat. A read-only
  // view of another user's chat gets none.
  const tipScope = useMemo<TipScope | null>(
    () =>
      isReadOnly
        ? null
        : {
            // Sessions created before the surface split carry no value: they are Studio chats.
            surface: session.surface ?? "posts",
            studioSource: session.studioSource ?? null,
            connectors: connectors ?? [],
            postCount: posts?.length ?? 0,
          },
    [isReadOnly, session.surface, session.studioSource, connectors, posts?.length],
  );

  // Raw ADK thoughts can echo internal instructions and read like a private
  // first-person note. Hide them in every user chat, both live and on reload.
  // Memoised to avoid re-rendering the transcript on each keystroke.
  const visibleMessages = useMemo(
    () => session.messages.filter((message) => message.type !== "thought"),
    [session.messages],
  );

  // Scroll to bottom when the transcript first has content. Double-rAF so the DOM is
  // fully laid out before scrolling (critical on mobile).
  useEffect(() => {
    if (messageCount > 0 && !hasInitiallyScrolled) {
      requestAnimationFrame(() => {
        requestAnimationFrame(() => {
          scrollToBottom(false);
          setHasInitiallyScrolled(true);
        });
      });
    }
  }, [messageCount, hasInitiallyScrolled, scrollToBottom]);

  // Scrolled up: a round arrow over the composer takes the reader to the latest, a dot once something
  // was added below (the chat made something and nothing showed it was there).
  const jumpButton = following ? null : (
    <Button
      type="button"
      variant="outline"
      size="icon"
      onClick={jumpToBottom}
      data-testid="chat-jump-latest"
      aria-label={formatMessage({ id: "chat.session.jump_latest", defaultMessage: "Jump to the latest" })}
      className="absolute bottom-full left-1/2 mb-3 -translate-x-1/2 rounded-full bg-panel shadow-card"
    >
      <ArrowDown className="size-4" strokeWidth={1.75} />
      {newBelow && <span aria-hidden data-testid="chat-jump-latest-dot" className="absolute right-0 top-0 size-2.5 rounded-full bg-primary ring-2 ring-background" />}
    </Button>
  );

  const composer = isReadOnly ? (
    <div ref={composerRef} className="sticky bottom-0 z-10 pb-2">
      {jumpButton}
      <OthersChatBar session={session} />
    </div>
  ) : composerOverride ? (
    <div ref={composerRef} className="sticky bottom-0 z-10 bg-background pb-2">{jumpButton}{composerOverride}</div>
  ) : (
    <div ref={composerRef} className="sticky bottom-0 z-10 pb-2">
      {jumpButton}
      <ComposerChatFilesContext.Provider value={chatFiles}>
      <ChatInputArea
        selectedPostIds={selectedPostIds}
        posts={posts ?? []}
        onClearSelection={onClearSelection ?? (() => {})}
        chatInputState={chatInputState}
        chatMessage={chatMessage}
        setChatMessage={setChatMessage}
        onSubmit={onSubmit}
        isLoading={isProcessing}
        onStop={onStop}
        isStopping={isStopping}
        modeSlug={session.mode?.slug ?? null}
        connectors={connectors}
        assistMode={session.studioSource === "assist"}
        placeholder={composerPlaceholder}
        attachments={attachments}
        imageSettings={imageSettings}
        header={composerHeader}
        unsent={unsent}
      />
      </ComposerChatFilesContext.Provider>
    </div>
  );

  return (
    <div data-chat-column className="flex min-h-0 min-w-0 flex-1 flex-col">
      {/* 52px with its border — the Studio rail's header beside it is too. */}
      <div className="flex min-h-13 flex-wrap items-center gap-2 border-b border-line2 px-3 py-1 md:px-4">
        {mobileLead && <div className="shrink-0 md:hidden">{mobileLead}</div>}
        <div className={`min-w-0 flex-1 ${mobileLead ? "" : "max-sm:basis-full"}`}>
          <div className="truncate font-display text-[15px] font-title tracking-[-0.02em] text-ink">{title}</div>
          <div className="mt-0.5 truncate text-[11px] text-faint">
            {isReadOnly ? <OthersChatSubtitle /> : subtitle}
          </div>
        </div>
        {isReadOnly && <OthersChatBack />}
        {!isReadOnly && headerActions}
      </div>

      {/* Scrollable container — overflow-anchor disabled since we manage scroll ourselves */}
      <div
        data-testid="chat-scroll-area"
        ref={scrollAreaRef}
        onScroll={handleScroll}
        className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden"
        style={{ overflowAnchor: "none" }}
      >
        <div className="mx-auto flex min-h-full w-full max-w-4xl flex-col px-3 md:px-3">
          {/* flex-1 pushes the scrolling-mode input to the bottom when content is
              short. contentRef observes only messages in either mode. */}
          <div data-testid="chat-transcript" ref={contentRef} className="flex-1 pt-6">
            {messageCount === 0 && !pendingMessage && session.unsentMessage && (
              <UnsentMessageNotice
                message={session.unsentMessage}
                reason={session.unsentReason}
                model={chatInputState.state.selectedModel?.slug}
                source={unsentCapture}
                isReadOnly={isReadOnly}
                onUseMessage={() => {
                  setChatMessage(session.unsentMessage ?? "");
                  setSourcePutBack(true);
                  focusComposer();
                }}
              />
            )}
            <MessageList
              messages={visibleMessages}
              emptyText={
                session.unsentMessage ? null : isReadOnly ? "This chat has no messages." : undefined
              }
              pendingMessage={shownPending}
              onRetry={onRetry}
              onEditFailed={onDiscardFailed ? editFailedTurn : undefined}
              isProcessing={isProcessing}
              isQueued={isQueued}
              parsedContent={session.parsedContent}
              webSearchResult={session.webSearchResult}
              webSearchSources={session.webSearchSources}
              modelNames={modelNames}
              tipScope={tipScope}
              renderMessageExtras={renderMessageExtras}
              onDeletePhoto={isReadOnly ? undefined : onDeletePhoto}
              onLoadToolSource={isReadOnly ? undefined : loadToolSource}
              onLoadToolWidget={isReadOnly ? undefined : loadToolWidget}
              onLoadDocumentText={getChatDocumentText}
              mediaRefs={mediaRefs}
              connectorSlugs={connectorSlugs}
            />
            {/* A later message the credit gate refused: its text survives a reload. */}
            {messageCount > 0 && !pendingMessage && !isProcessing && session.unsentMessage && session.unsentReason === "plan_limit" && (
              <UnsentMessageNotice
                later
                message={session.unsentMessage}
                reason={session.unsentReason}
                model={chatInputState.state.selectedModel?.slug}
                isReadOnly={isReadOnly}
                onUseMessage={() => {
                  setChatMessage(session.unsentMessage ?? "");
                  focusComposer();
                }}
              />
            )}
            {belowMessages}
            {/* The selected-post chip grows the composer by its row. This bottom
                padding resizes the observed transcript, so a view at the bottom
                follows and the chip never covers the last timestamp (390 px). */}
            {selectionNumbers(posts ?? [], selectedPostIds).length > 0 && <div aria-hidden data-testid="chat-chip-spacer" className="h-3" />}
            {/* Room under the last line for the failed-publishes button over the composer. */}
            <div aria-hidden data-testid="chat-failures-spacer" className="h-[var(--publish-failures-reserve,0px)]" />
            {/* 20 px of air between the last message and the composer. */}
            <div aria-hidden className="h-5" />
          </div>

          {composer}
        </div>
      </div>
    </div>
  );
}

/** Shared loading / error / not-found states for a chat session page. */
export function ChatSessionStatus({
  isLoading,
  error,
  notFound,
  loadingLabel,
}: {
  isLoading: boolean;
  error: string | null;
  notFound: boolean;
  /** The loader's line in place of "Loading session..." (the Studio's start says what is starting). */
  loadingLabel?: string;
}) {
  if (isLoading) {
    return (
      <div className="flex h-full items-center justify-center">
        <div className="flex flex-col items-center gap-4">
          <Loader2 className="size-8 animate-spin text-muted-foreground" />
          <p className="text-sm text-muted-foreground">
            {loadingLabel ?? <FormattedMessage id="chat.session.loading" defaultMessage="Loading session..." />}
          </p>
        </div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="flex h-full items-center justify-center">
        <div className="flex flex-col items-center gap-4 text-center">
          <p className="text-block-text">{error}</p>
          <button
            onClick={() => window.location.reload()}
            className="tap-target text-sm text-muted-foreground underline hover:text-foreground"
          >
            <FormattedMessage id="chat.session.try_again" defaultMessage="Try again" />
          </button>
        </div>
      </div>
    );
  }

  if (notFound) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-2">
        <p className="text-muted-foreground">
          <FormattedMessage id="chat.session.not_found" defaultMessage="This chat was removed or doesn’t exist." />
        </p>
        <Link href={START_PATH} className="tap-target text-sm text-muted-foreground underline hover:text-foreground">
          <FormattedMessage id="chat.session.start_new" defaultMessage="Start a new chat" />
        </Link>
      </div>
    );
  }

  return null;
}

function hostOf(url: string): string {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}
