"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useParams } from "next/navigation";
import { useIntl } from "react-intl";
import { CONNECTORS_CHANGED_EVENT, listConnectors } from "@/services/connectors";
import { ensureNetworksLoaded, useNetworks } from "@/contexts/NetworksContext";
import { isAvailableNetwork } from "@/lib/networkLimits";
import { refreshSavedModels } from "@/lib/savedModels";
import { useAuth } from "@/hooks/useAuth";
import { useChatInputState } from "@/hooks/useChatInputState";
import { useChatMessage } from "@/hooks/chat/useChatMessage";
import { useChatSession } from "@/hooks/chat/useChatSession";
import { useStudioRail } from "@/components/studio/StudioRailContext";
import { postsColumnVisible } from "@/components/chat/session/StudioPostsWorkspace";
import { useHistory } from "@/contexts/HistoryContext";
import { useReferenceData } from "@/hooks/useReferenceData";
import { useChatRenames } from "@/hooks/useStudioProjects";
import type { ConnectorResponse } from "@/types/connector";
import type { PendingMessage } from "@/components/chat/MessageList";
import type { ChatPhoto, SessionDetail } from "@/types/session";
import { deleteChatPhoto } from "@/services/chatAttachments";
import { useChatPhotoViewerOpen } from "@/components/chat/attachments/ChatPhotoDialog";
import { accountsDelta, mergeServerAccounts, saveChatDefault } from "@/components/chat/session/chatAccounts";
import { chatMediaItems } from "@/components/studio/workspace/chatMedia";
import { useStudioPostSelection } from "./useStudioPostSelection";
import { useStudioPostActions } from "./useStudioPostActions";

const EMPTY_CONNECTORS: ConnectorResponse[] = [];

export function useStudioProject() {
  const params = useParams();
  const sessionId = params.id as string;
  const { refreshUser } = useAuth();
  const { formatMessage } = useIntl();

  const [loadedConnectors, setConnectors] = useState<ConnectorResponse[] | null>(null);
  const connectors = loadedConnectors ?? EMPTY_CONNECTORS;
  const networks = useNetworks();
  const needsPlanAccount = loadedConnectors !== null && (connectors.length === 0 || (
    networks !== null && !networks.networks.some(network =>
      !network.paused && connectors.some(connector => connector.platform === network.platform)
    )
  ));

  const { setRailHidden } = useStudioRail();
  const { chatMessage, setChatMessage, handleQuoteText } = useChatMessage();
  // The chat writes only for accounts on a network the user may use: one on a
  // network closed to them (a preview network after their access ended) is
  // dropped from the chat's accounts, the next of them leading.
  // (A fresh list each render is fine: the hook keys it by its ids; `useNetworks` above re-renders on the catalog.)
  const chatConnectionIds = loadedConnectors === null
    ? null
    : loadedConnectors.filter((c) => isAvailableNetwork(c.platform)).map((c) => c.id);
  const chatInputState = useChatInputState({ scope: "posts", connectionIds: chatConnectionIds });
  const { data: refs } = useReferenceData();

  const [postsSheetOpen, setPostsSheetOpenState] = useState(false);
  // A sheet a turn end opened by itself is a peek: non-modal, and the focus stays
  // where the user types — a modal one took the composer's click and Enter, and the
  // next message was lost. An open asked for (a click) ends the peek;
  // a close keeps it until then, so the closing sheet never turns modal mid-animation.
  const [postsSheetPeek, setPostsSheetPeek] = useState(false);
  const setPostsSheetOpen = useCallback((open: boolean) => {
    setPostsSheetOpenState(open);
    if (open) setPostsSheetPeek(false);
  }, []);
  const [isDesktopPanelOpen, setIsDesktopPanelOpen] = useState<boolean | null>(null);

  // History drawer state from context
  const { setHasArchivedPosts } = useHistory();

  // When a turn ends on a model the system chose (the keys-empty fallback, a
  // failover) and the composer shows another, the composer follows it,
  // unless the composer holds the user's own pick. Compared with what the composer
  // shows, not what the session said at load: a chat opened from Home loads with
  // its first turn already resolved, and the composer may show the references'
  // default from a moment earlier (the chip stayed "Sonnet 5.5").
  const selectedModel = chatInputState.state.selectedModel;
  const { setSelectedModel } = chatInputState.actions;
  // The chat's model as the server last had it, and the one the last message was sent with: an answer on neither is one
  // the message's words chose ("from now on write with Opus").
  const serverModelRef = useRef<string | null>(null);
  const sentModelRef = useRef<string | null>(null);
  const followTurnModel = useCallback((fresh: SessionDetail) => {
    // The words may have named an image or video model too: the pills show it (`savedModels`).
    const refreshed = refreshSavedModels();
    const answered = fresh.model;
    const before = serverModelRef.current;
    serverModelRef.current = answered?.slug ?? before;
    if (answered?.picked && answered.slug !== before && answered.slug !== sentModelRef.current
      && selectedModel?.slug === sentModelRef.current) {
      // Once the account's models are read: the pick is already theirs there, with nothing to save again.
      void refreshed.then(() => setSelectedModel({ slug: answered.slug, name: answered.name, picked: true }));
      return;
    }
    if (!answered || answered.picked || selectedModel?.picked) return;
    if (selectedModel?.slug === answered.slug) return;
    setSelectedModel({ slug: answered.slug, name: answered.name });
  }, [selectedModel, setSelectedModel]);

  // The composer is synced from the session on load, so its state — empty values
  // included — is the config for this turn. Cleared values go out as null/[] rather
  // than being dropped, or the drawer's Clear buttons only ever hide the pill while
  // the agent keeps the old setting.
  const formatsLoaded = chatInputState.referenceData !== null;
  const buildSendConfig = useCallback(() => {
    sentModelRef.current = chatInputState.state.selectedModel?.slug ?? null;
    return {
      model: chatInputState.state.selectedModel || undefined,
      languages: chatInputState.state.selectedLanguages,
      // Until the formats load nothing says a held one is still offered: left as the server has it.
      postType: formatsLoaded ? chatInputState.state.selectedPostType : undefined,
      charLimit: chatInputState.state.selectedLength
        ? parseInt(chatInputState.state.selectedLength, 10)
        : null,
      socialConnectionId: chatInputState.state.selectedConnectionId,
      // Every account of the chat, the main one first ([] clears them).
      socialConnectionIds: chatInputState.state.selectedConnectionIds,
    };
  }, [
    chatInputState.state.selectedModel,
    chatInputState.state.selectedLanguages,
    chatInputState.state.selectedPostType,
    formatsLoaded,
    chatInputState.state.selectedLength,
    chatInputState.state.selectedConnectionId,
    chatInputState.state.selectedConnectionIds,
  ]);

  // The chat column's own (its composer's files live there): puts a failed message's words and photos back.
  const putBackFailedRef = useRef<((failed: PendingMessage) => void) | null>(null);
  const onFailedDisplaced = useCallback((failed: PendingMessage) => putBackFailedRef.current?.(failed), []);
  const {
    session,
    setSession,
    isLoading,
    isStartingTurn,
    notFound,
    error,
    pendingMessage,
    isProcessing,
    isQueued,
    showConnectModal,
    setShowConnectModal,
    send,
    stop,
    isStopping,
    retry,
    discardFailed,
    refresh,
  } = useChatSession(sessionId, {
    expectedSurface: "posts", buildSendConfig, onTurnComplete: followTurnModel, onFailedDisplaced, fastFirstStatus: true, waitForTurnEnd: true,
  });

  // Renamed in the chats list: the header and the tab say so at once.
  useChatRenames(({ sessionId: renamed, title }) => {
    if (renamed === sessionId) setSession((prev) => (prev ? { ...prev, title } : prev));
  });

  // Connectors are offered where the agent can use them: the server's `connectors_available`
  // (agent v2's chats — every Home chat, a card's after its first turn); any other chat's tab says it cannot.
  // Every ready connector is in every such chat; the composer's `@slug` only points the agent at one.
  const toolConnectorsAvailable = !!session && session.isOwner && session.toolConnectorsAvailable === true;
  const toolConnectors = useMemo(() => ({ available: toolConnectorsAvailable }), [toolConnectorsAvailable]);

  // Sync the composer from the session once it loads.
  const syncedRef = useRef<string | null>(null);
  // The chat's default as the server last sent it: a change made elsewhere (a turn's "write for LinkedIn")
  // shows in "Write for" too, as a delta over what the composer holds — a pick not sent yet is merged, never
  // overwritten.
  const serverAccountsRef = useRef<string[] | null>(null);
  const serverAccounts = (session?.socialConnectionIds ?? []).join(",");
  const selectedConnectionIds = chatInputState.state.selectedConnectionIds;
  const { setSelectedConnectionIds } = chatInputState.actions;
  useEffect(() => {
    if (!session) return;
    const now = session.socialConnectionIds ?? [];
    if (syncedRef.current !== session.id) {
      syncedRef.current = session.id;
      serverModelRef.current = session.model?.slug ?? null;
      // A chat begun on Home: its first message went with the model the chat was made with.
      sentModelRef.current ??= serverModelRef.current;
      serverAccountsRef.current = now;
      chatInputState.actions.syncFromSession(session);
    } else if (serverAccounts && serverAccountsRef.current && serverAccountsRef.current.join(",") !== serverAccounts) {
      const before = serverAccountsRef.current;
      serverAccountsRef.current = now;
      setSelectedConnectionIds(mergeServerAccounts(selectedConnectionIds, before, now));
    }
    // The composer's pick is read, not followed: only a server change merges into it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [session, serverAccounts, chatInputState.actions]);

  // "Write for" is where new posts go: a change is saved at once (a delta); posts on the board keep
  // their own accounts. Mid-turn, and in an AI-app chat (the server refuses drafts_only), it stays the composer's
  // pick, sent with the next message.
  const pickAccounts = useCallback((ids: string[]) => {
    const before = selectedConnectionIds;
    if (!session || !session.isOwner || isProcessing || session.createdVia) {
      setSelectedConnectionIds(ids);
      return;
    }
    const { add, remove } = accountsDelta(before, ids);
    if (!add.length && !remove.length) return;
    setSelectedConnectionIds(ids);
    void saveChatDefault({ sessionId, add, remove, onSession: setSession, formatMessage }).then((next) => {
      if (!next) setSelectedConnectionIds(before);
    });
  }, [selectedConnectionIds, session, isProcessing, setSelectedConnectionIds, sessionId, setSession, formatMessage]);
  const composerState = useMemo(() => ({
    ...chatInputState,
    actions: { ...chatInputState.actions, setSelectedConnectionIds: pickAccounts, keepOneAccount: !!session && !isProcessing },
  }), [chatInputState, pickAccounts, session, isProcessing]);

  // Another user's project is a read-only preview. Hide the viewer's
  // personal project rail so ownership is never ambiguous.
  useEffect(() => {
    setRailHidden(Boolean(session && !session.isOwner));
    return () => setRailHidden(false);
  }, [session, setRailHidden]);

  // Update hasArchivedPosts in context when session changes
  useEffect(() => {
    setHasArchivedPosts(
      session?.archivedPosts?.length ? session.archivedPosts.length > 0 : false
    );
  }, [session?.archivedPosts?.length, setHasArchivedPosts]);

  // Initialize desktop panel visibility from session: open if posts already exist, or the chat's files (its Media
  // tab). Adjusted while rendering, not in an effect (react.dev "you might not need an effect").
  if (isDesktopPanelOpen === null && session) {
    setIsDesktopPanelOpen(session.posts.length > 0 || chatMediaItems(session.messages).length > 0);
  }

  // Show the posts when a writer turn ends — never on a plain load of an old chat.
  // Opens whichever is on screen: the column where it docks (studioSplit), else the
  // sheet (a laptop below 1440px has no column). The processing
  // edge is tracked in state and handled while rendering, as above.
  const [prevProcessing, setPrevProcessing] = useState(false);
  const [messagesCountBeforeProcessing, setMessagesCountBeforeProcessing] = useState(0);
  const [sheetAfterConnect, setSheetAfterConnect] = useState(false);
  const photoViewerOpen = useChatPhotoViewerOpen();
  if (isProcessing !== prevProcessing) {
    setPrevProcessing(isProcessing);
    // When processing starts, snapshot the current messages count
    if (isProcessing && session) {
      setMessagesCountBeforeProcessing(session.messages.length);
    }
    // When processing finishes, check if any writer-related tool calls appeared
    if (!isProcessing && session && session.posts.length > 0) {
      const newMessages = session.messages.slice(messagesCountBeforeProcessing);
      const writerToolUsed = newMessages.some((m) => {
        if (m.type === "post") return true;
        if (m.type === "tool_call") {
          const toolName = m.toolName || m.content;
          return toolName === "create_post" || toolName === "update_post" || toolName.startsWith("writer_");
        }
        return false;
      });
      if (writerToolUsed) {
        if (postsColumnVisible()) setIsDesktopPanelOpen(true);
        // The one-time connect prompt opens at this same turn end, and a chat photo
        // may be open in its viewer: never stack the sheet with either — open the
        // sheet once it closes (above the viewer it would take the viewer's clicks).
        else if (showConnectModal || photoViewerOpen) setSheetAfterConnect(true);
        else if (!postsSheetOpen) { setPostsSheetOpenState(true); setPostsSheetPeek(true); }
      }
    }
  }
  // The first post landing opens the column on a wide screen, whatever the turn's
  // messages look like (the first turn of a new chat started before this page).
  const [prevPostCount, setPrevPostCount] = useState<number | null>(null);
  const postCount = session ? session.posts.length : null;
  if (postCount !== prevPostCount) {
    setPrevPostCount(postCount);
    if (prevPostCount === 0 && postCount && postCount > 0 && postsColumnVisible()) setIsDesktopPanelOpen(true);
  }
  if (sheetAfterConnect && !showConnectModal && !photoViewerOpen) {
    setSheetAfterConnect(false);
    if (!postsSheetOpen) { setPostsSheetOpenState(true); setPostsSheetPeek(true); }
  }

  // Fetch connectors
  // With the catalog, so the chat's accounts are checked against it (above).
  // Again once an account is reconnected here (a Reconnect over the chat): its mark clears.
  useEffect(() => {
    const load = () => {
      Promise.all([listConnectors(), ensureNetworksLoaded().catch(() => {})])
        .then(([res]) => setConnectors(res.connectors))
        .catch(() => {});
    };
    load();
    window.addEventListener(CONNECTORS_CHANGED_EVENT, load);
    return () => window.removeEventListener(CONNECTORS_CHANGED_EVENT, load);
  }, []);

  // Derive displayed connection info from the selected account (without mutating session state)
  const selectedConnectionId = chatInputState.state.selectedConnectionId;
  const activeConnector = connectors.find(c => c.id === selectedConnectionId);
  const displayConnectionId = selectedConnectionId ?? session?.socialConnectionId ?? null;
  const displayPlatform = activeConnector?.platform ?? session?.socialConnectionPlatform ?? null;
  const displayUsername = activeConnector?.platform_username ?? session?.socialConnectionUsername ?? null;
  const displayAvatarUrl = activeConnector?.platform_avatar_url ?? session?.socialConnectionAvatarUrl ?? null;

  // The photo viewer's Delete: the photo leaves its bubble and the agent forgets it (409 mid-turn); `everywhere`:
  // its library file is deleted too (a card's Delete everywhere).
  const handleDeletePhoto = useCallback(async (photo: ChatPhoto, options?: { everywhere?: boolean; force?: boolean }) => {
    await deleteChatPhoto(photo.id, options);
    await refresh();
  }, [refresh]);

  const selection = useStudioPostSelection({ sessionId, session, setSession, isProcessing, send, chatInputState });
  const postActions = useStudioPostActions({ sessionId, session, setSession, connectors });
  return {
    sessionId, session, setSession, isLoading, isStartingTurn, notFound, error, pendingMessage, isProcessing, isQueued,
    showConnectModal, setShowConnectModal, stop, isStopping, retry, discardFailed, putBackFailedRef, refresh, refreshUser, handleDeletePhoto,
    chatInputState: composerState, chatMessage, setChatMessage, handleQuoteText,
    toolConnectors,
    connectors, needsPlanAccount, refs, postsSheetOpen, setPostsSheetOpen, postsSheetPeek, isDesktopPanelOpen, setIsDesktopPanelOpen,
    displayConnectionId, displayPlatform, displayUsername, displayAvatarUrl,
    ...selection, ...postActions,
  };
}

export type StudioProjectController = ReturnType<typeof useStudioProject>;
