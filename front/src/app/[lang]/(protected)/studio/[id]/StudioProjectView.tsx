"use client";

import { useIntl } from "react-intl";
import { ConnectAccountsModal } from "@/components/connectors/ConnectAccountsModal";
import { ChatSessionStatus, ChatSessionView } from "@/components/chat/session/ChatSessionView";
import { StudioPostsWorkspace, workColumn } from "@/components/chat/session/StudioPostsWorkspace";
import { StudioPlanTab } from "@/components/studio/workspace/StudioPlanTab";
import { StudioMediaTab } from "@/components/studio/workspace/StudioMediaTab";
import { chatMediaItems } from "@/components/studio/workspace/chatMedia";
import { STUDIO_SPLIT_ROW } from "@/components/studio/workspace/studioSplit";
import { studioProjectHeading, StudioProjectHeaderActions } from "@/components/studio/StudioProjectHeading";
import { ArchiveOfferButton } from "@/components/chat/ArchiveOfferButton";
import { boardSelection } from "@/components/chat/boardSelection";
import { ChatPostsProvider, withAttachedPhoto, withReplacedPhoto } from "@/components/chat/attachments/ChatPostsContext";
import { ChatImageActionsProvider } from "@/components/chat/imageMode/ChatImageActionsContext";
import { ChatVideoActionsProvider } from "@/components/chat/cards/ChatVideoActionsContext";
import { ComposerToolConnectorsContext } from "@/components/chat/composer/composerToolConnectors";
import { ChatDocumentTitle } from "@/components/layout/AppDocumentTitle";
import type { SessionPostUpdateOptions } from "@/components/post/useSessionPostSchedule";
import { rememberCover } from "@/components/post/youtubeCover";
import type { SessionDetail } from "@/types/session";
import type { StudioProjectController } from "./useStudioProject";
import { usePlanSlots } from "./usePlanSlots";
import { useStudioWorkPanel } from "./useStudioWorkPanel";

interface StudioProjectViewProps { controller: StudioProjectController }

export function StudioProjectView({ controller }: StudioProjectViewProps) {
  const intl = useIntl();
  const { formatMessage } = intl;
  const {
    sessionId, session, setSession, isLoading, isStartingTurn, notFound, error, pendingMessage, isProcessing, isQueued,
    showConnectModal, setShowConnectModal, stop, isStopping, retry, discardFailed, putBackFailedRef, refresh, refreshUser, handleDeletePhoto,
    chatInputState, chatMessage, setChatMessage, handleQuoteText,
    connectors, refs, postsSheetOpen, setPostsSheetOpen, postsSheetPeek, isDesktopPanelOpen, setIsDesktopPanelOpen,
    displayConnectionId, displayPlatform, displayUsername, displayAvatarUrl,
    toggleSelect, clearSelection, handleSendMessage, handleArchiveOffer, handleDismissArchiveOffer,
    handleRemovePost, handleRemoveOtherPosts, handlePostToSocial, handleAddToPost, handleShadowCreated, handleFormatPost,
  } = controller;
  const work = useStudioWorkPanel(controller);
  const planSlots = usePlanSlots({
    sessionId, session, connectors, chatAccountIds: chatInputState.state.selectedConnectionIds, isProcessing: !!isProcessing,
    showPost: work.showPost, onChanged: work.planSlotUsed,
  });
  if (isLoading || error || notFound || !session) {
    // A new chat's first turn: the same line the /studio start showed, so the
    // click → navigate → load handoff reads as one loader.
    return (
      <ChatSessionStatus
        isLoading={isLoading}
        error={error}
        notFound={notFound || !session}
        loadingLabel={isStartingTurn ? formatMessage({ id: "studio.start.starting_chat", defaultMessage: "Starting a new chat…" }) : undefined}
      />
    );
  }

  const isReadOnly = !session.isOwner;
  // Read-only: the owner's YouTube covers, known before the cards read them — their library read is the owner's.
  session.boardCovers?.forEach(rememberCover);
  // The ticked posts: none on a board of fewer than two, none shown read-only.
  const selectedPostIds = isReadOnly ? [] : boardSelection(session);
  const { projectTitle, sourceLabel } = studioProjectHeading(session, intl);

  const postsPanelProps = {
    posts: session.posts,
    selectedPostIds,
    isProcessing,
    onToggleSelect: isReadOnly ? undefined : toggleSelect,
    onRemovePost: isReadOnly ? undefined : handleRemovePost,
    onRemoveOtherPosts: isReadOnly ? undefined : handleRemoveOtherPosts,
    onAddToPost: isReadOnly ? undefined : handleAddToPost,
    onRegenerate: isReadOnly ? undefined : work.composeRecreate,
    onRegenerateWithModel: isReadOnly ? undefined : work.composeRecreate,
    models: isReadOnly ? undefined : refs?.aiModels,
    onPostToSocial: isReadOnly ? undefined : (connectors.length > 0 ? handlePostToSocial : undefined),
    onPostUpdate: isReadOnly ? undefined : (updatedSession: SessionDetail, options?: SessionPostUpdateOptions) => {
      // Posts + archivedPosts; a whole GET's messages too (its receipts read where each action stands now) —
      // never mid-turn, nor from a GET older than the transcript shown (fewer messages: sent before a turn ended).
      // The chat's default and its posts' accounts as the server has them.
      setSession(prev => prev ? {
        ...prev,
        ...(options?.posts === false ? {} : {
          posts: updatedSession.posts, archivedPosts: updatedSession.archivedPosts,
          socialConnectionIds: updatedSession.socialConnectionIds, postsConnectionIds: updatedSession.postsConnectionIds,
        }),
        ...(options?.messages && !isProcessing && updatedSession.messages.length >= prev.messages.length ? { messages: updatedSession.messages } : {}),
      } : updatedSession)
    },
    onQuoteText: isReadOnly ? undefined : handleQuoteText,
    sessionId,
    userName: displayUsername ?? (isReadOnly ? (session.ownerName ?? undefined) : undefined),
    userAvatarUrl: displayAvatarUrl ?? (isReadOnly ? (session.ownerAvatarUrl ?? undefined) : undefined),
    platform: displayPlatform,
    // Read-only: the owner's accounts this chat names, to show the cards' accounts — never the viewer's.
    connectors: isReadOnly ? (session.boardConnectors ?? []) : connectors,
    boundConnectionId: displayConnectionId,
    onShadowCreated: isReadOnly ? undefined : handleShadowCreated,
    renderPlacing: work.renderPlacing,
    saveDraft: work.saveDraft,
    formatPost: isReadOnly ? undefined : handleFormatPost,
    readOnly: isReadOnly,
  };

  const mediaCount = chatMediaItems(session.messages).length;
  const column = workColumn(session.posts.length, mediaCount, !!isDesktopPanelOpen, work.tab, work.emptyPostsAsked);
  const headerActions = (
    <StudioProjectHeaderActions
      shareSessionId={!isReadOnly && session.messages.length > 0 ? sessionId : undefined}
      isProcessing={!!isProcessing}
      postCount={session.posts.length}
      sheetOpen={postsSheetOpen}
      onSheetOpenChange={setPostsSheetOpen}
      column={column}
      onToggleDesktop={() => {
        // An empty board's toggle opens what its column shows (the Media picked or there by default, else the Plan).
        if (session.posts.length === 0 && column.tab !== "media") work.changeTab("plan");
        setIsDesktopPanelOpen(!column.open);
      }}
    />
  );

  return (
    <ChatPostsProvider
      enabled={!isReadOnly}
      sessionId={sessionId}
      posts={session.posts}
      messages={session.messages}
      busy={!!isProcessing}
      onAttached={(postId, result) => {
        setSession(prev => prev ? { ...prev, posts: withAttachedPhoto(prev.posts, postId, result) } : prev)
        // The image cards say where their image is now, and a photo drawn after a Stop got its number.
        void refresh()
      }}
      onReplaced={(result) => {
        setSession(prev => prev ? { ...prev, posts: withReplacedPhoto(prev.posts, result) } : prev)
        void refresh()
      }}
      onShowPost={work.showPost}
    >
    <ChatImageActionsProvider value={work.postImageActions}>
    <ChatVideoActionsProvider value={work.videoActions}>
    <div
      // The chat's header row (ChatSessionView's first row; its menu and Chats buttons now
      // live in the shell's bar): from md it starts clear of the Chats toggle while that
      // floats over this corner (SidePanel's --side-panel-inset); below sm its title keeps
      // the row beside the actions, as it did beside the menu button (a lead-less row would
      // put it on a line of its own). Nothing else in the chat moves.
      // The row the work column docks in (studioSplit measures it, the classes query it).
      data-studio-split=""
      className={`${STUDIO_SPLIT_ROW} flex h-full flex-row overflow-hidden md:[&>div:first-child>div:first-child]:pl-[var(--side-panel-inset,1rem)] max-sm:[&>div:first-child>div:first-child>div:first-child]:basis-0`}
    >
      <ChatDocumentTitle name={projectTitle} />
      <ComposerToolConnectorsContext.Provider value={controller.toolConnectors}>
      <ChatSessionView
        session={session}
        title={projectTitle}
        subtitle={sourceLabel}
        headerActions={headerActions}
        chatInputState={chatInputState}
        chatMessage={chatMessage}
        setChatMessage={setChatMessage}
        onSubmit={(options) => {
          // A message typed while the turn end's peek is open: the chat it goes to is behind it.
          if (postsSheetOpen && postsSheetPeek) setPostsSheetOpen(false);
          return handleSendMessage(options);
        }}
        onStop={stop}
        isStopping={isStopping}
        onRetry={retry}
        onDiscardFailed={discardFailed}
        putBackFailedRef={putBackFailedRef}
        isProcessing={isProcessing}
        isQueued={isQueued}
        pendingMessage={pendingMessage}
        connectors={connectors}
        selectedPostIds={selectedPostIds}
        posts={session.posts}
        onClearSelection={clearSelection}
        renderMessageExtras={work.renderMessageExtras}
        onDeletePhoto={isReadOnly ? undefined : handleDeletePhoto}
        imageSettings={work.imageSettings}
        belowMessages={
          isReadOnly ? undefined : (
            <ArchiveOfferButton
              offer={session.archiveOffer}
              accounts={connectors}
              disabled={isProcessing}
              onArchive={handleArchiveOffer}
              onDismiss={handleDismissArchiveOffer}
            />
          )
        }
        composerPlaceholder={
          session.studioSource === "assist"
            ? formatMessage({
                id: "studio.project.composer_assist",
                defaultMessage: "Ask for advice, ideas or feedback — or say \"write it\" when ready...",
              })
            : formatMessage({
                id: "studio.project.composer_default",
                defaultMessage: "Ask to refine, rewrite, or generate a new post...",
              })
        }
      />
      </ComposerToolConnectorsContext.Provider>

      <StudioPostsWorkspace
        panelProps={postsPanelProps}
        archivedPosts={session.archivedPosts}
        sessionId={sessionId}
        selectedPostIds={selectedPostIds}
        onClearSelection={isReadOnly ? undefined : clearSelection}
        postCount={session.posts.length}
        isProcessing={isProcessing}
        desktopOpen={!!isDesktopPanelOpen}
        sheetOpen={postsSheetOpen}
        sheetPeek={postsSheetPeek}
        onSheetOpenChange={setPostsSheetOpen}
        onRemoveOtherPosts={isReadOnly ? undefined : handleRemoveOtherPosts}
        onRestoreComplete={isReadOnly ? undefined : (updatedSession) => setSession(updatedSession)}
        tab={work.tab}
        onTabChange={work.changeTab}
        emptyPostsAsked={work.emptyPostsAsked}
        reveal={work.reveal}
        newPost={work.newPost}
        onHideColumn={isReadOnly ? undefined : () => setIsDesktopPanelOpen(false)}
        mediaCount={mediaCount}
        renderMedia={() => (
          <StudioMediaTab messages={session.messages} busy={!!isProcessing} actions={isReadOnly ? undefined : work.mediaActions} />
        )}
        renderPlan={(active) => isReadOnly ? (
          // The Plan reads the viewer's calendar: a non-owner's would show their own week, not the owner's.
          <p className="py-6 text-sm text-dim" data-testid="studio-plan-read-only">
            {formatMessage({ id: "studio.plan.read_only", defaultMessage: "The owner's plan isn't shown here." })}
          </p>
        ) : (
          <StudioPlanTab
            active={active}
            needsAccount={controller.needsPlanAccount}
            accountIds={work.planAccountIds}
            sessionId={sessionId}
            weekStart={work.weekStart}
            onWeekStartChange={work.changeWeekStart}
            view={work.planView}
            onViewChange={work.changePlanView}
            day={work.planDay}
            onDayChange={work.changePlanDay}
            channels={work.planChannels}
            onChannelsChange={work.setPlanChannels}
            followChatWeek={!work.weekPicked}
            highlightedId={work.highlightedId}
            revealKey={work.planReveal}
            onPickSlot={planSlots.pickSlot}
            slotPosts={planSlots.slotPosts}
            onSchedulePost={planSlots.schedulePost}
            refreshKey={work.refreshKey}
            onChanged={work.refreshSession}
          />
        )}
      />

      {/* One for the column and the sheet: it outlives the sheet a click in it may close. */}
      {planSlots.modal}
      {work.publishDialog}

      <ConnectAccountsModal
        open={showConnectModal}
        onOpenChange={setShowConnectModal}
        title={formatMessage({ id: "studio.project.connect_title", defaultMessage: "Connect a channel to publish from the chat" })}
        entryPoint="chat_session"
        onConnected={() => refreshUser()}
      />
    </div>
    </ChatVideoActionsProvider>
    </ChatImageActionsProvider>
    </ChatPostsProvider>
  );
}
