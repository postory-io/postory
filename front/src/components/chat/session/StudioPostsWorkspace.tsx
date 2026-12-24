"use client";

import { History, ListX, PanelRight, X } from "lucide-react";
import { useRef, type MouseEvent, type ReactNode } from "react";
import { useIntl } from "react-intl";

import { HistorySheet } from "@/components/chat/HistorySheet";
import { SessionPostsCardList, type SessionPostsPanelProps } from "@/components/chat/SessionPostsPanel";
import { StudioWorkPanel } from "@/components/studio/workspace/StudioWorkPanel";
import { SPLIT_HIDE, SPLIT_SHOW_INLINE_FLEX, studioSplitFits } from "@/components/studio/workspace/studioSplit";
import type { StudioWorkTab } from "@/components/studio/workspace/types";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useHistory } from "@/contexts/HistoryContext";
import { cn } from "@/lib/utils";
import type { SessionDetail, SessionPost } from "@/types/session";

/** Whether the persistent posts column is on screen (studioSplit; else the sheet is the way to see posts). */
export function postsColumnVisible(): boolean {
  return studioSplitFits();
}

/** What the desktop work column shows (its tab) and whether it is open; the panel and the header toggle read it. */
export interface WorkColumn {
  tab: StudioWorkTab;
  open: boolean;
}

/**
 * An empty board shows the Plan, unless its Posts tab was clicked there: then
 * it says why the board is empty, never silently staying on Plan. Its
 * column opens only for the Plan someone asked for (a calendar reply, a
 * receipt, the header toggle) or a clicked Posts tab, never left over from posts.
 * The Media tab is the chat's files, whatever the board holds: it stays as picked.
 * By default: posts on the board → Posts; none but the chat has files → Media, its column open;
 * neither → Plan.
 */
export function workColumn(postCount: number, mediaCount: number, desktopOpen: boolean, tab: StudioWorkTab, emptyPostsAsked: boolean): WorkColumn {
  const showEmptyPosts = postCount === 0 && emptyPostsAsked && tab === "posts";
  const mediaByDefault = postCount === 0 && !showEmptyPosts && tab === "posts" && mediaCount > 0;
  return {
    tab: mediaByDefault ? "media" : postCount === 0 && !showEmptyPosts && tab !== "media" ? "plan" : tab,
    open: desktopOpen && (postCount > 0 || tab === "plan" || tab === "media" || showEmptyPosts || mediaByDefault),
  };
}

export interface StudioPostsWorkspaceProps {
  panelProps: Omit<SessionPostsPanelProps, "className">;
  archivedPosts: SessionPost[];
  sessionId: string;
  /** The ticked posts (`boardSelection`); Remove other posts keeps them. */
  selectedPostIds: readonly string[];
  /** The bar's "N selected ×" (a phone's sheet covers the composer's chip): nothing selected. */
  onClearSelection?: () => void;
  postCount: number;
  isProcessing: boolean;
  desktopOpen: boolean;
  sheetOpen: boolean;
  /** The sheet was opened by a turn end, not asked for: StudioWorkPanel's `sheetPeek`. */
  sheetPeek?: boolean;
  onSheetOpenChange: (open: boolean) => void;
  /** None (a read-only chat): no Remove other posts. */
  onRemoveOtherPosts?: () => void;
  /** None (a read-only chat): the history lists, never restores or deletes. */
  onRestoreComplete?: (session: SessionDetail) => void;
  /** The work panel's tab; with no post on the board it shows the Plan. */
  tab: StudioWorkTab;
  onTabChange: (tab: StudioWorkTab) => void;
  /** The Posts tab was clicked while the board was empty (useStudioWorkPanel): it shows the empty note. */
  emptyPostsAsked: boolean;
  /** The Plan tab's body (the chat accounts' week); `active` while it is on screen. */
  renderPlan: (active: boolean) => ReactNode;
  /** The Media tab's body (the chat's pictures and clips), rendered only while on screen. */
  renderMedia: () => ReactNode;
  /** How many files the Media tab holds. */
  mediaCount: number;
  /** A selector in the panel to scroll to (a receipt's item). */
  reveal?: string | null;
  /** The post a finished turn added: `StudioWorkPanel`'s `newPost`. */
  newPost?: string | null;
  /** Closes the docked column, from its bar's right end. None (a read-only chat, whose header has no way back): no button. */
  onHideColumn?: () => void;
}

/**
 * Everything to the right of the post-studio transcript: the work panel — Posts
 * (the board's cards), Plan (the accounts' week) and Media (the chat's files) — as a column where
 * it docks (studioSplit) and a sheet elsewhere, and the archived-post history.
 */
export function StudioPostsWorkspace({
  panelProps,
  archivedPosts,
  sessionId,
  selectedPostIds,
  onClearSelection,
  postCount,
  isProcessing,
  desktopOpen,
  sheetOpen,
  sheetPeek = false,
  onSheetOpenChange,
  onRemoveOtherPosts,
  onRestoreComplete,
  tab,
  onTabChange,
  emptyPostsAsked,
  renderPlan,
  renderMedia,
  mediaCount,
  reveal,
  newPost,
  onHideColumn,
}: StudioPostsWorkspaceProps) {
  const { isOpen: historyOpen, peeking: historyPeeking, openHistory, closeHistory, hasArchivedPosts } = useHistory();
  const { formatMessage } = useIntl();
  const { tab: shownTab, open: columnOpen } = workColumn(postCount, mediaCount, desktopOpen, tab, emptyPostsAsked);

  // The bar's "N selected ×" goes away once used: focus goes to the first card's checkbox.
  const boardRef = useRef<HTMLDivElement>(null);
  const clearSelection = () => {
    onClearSelection?.();
    boardRef.current?.querySelector<HTMLElement>("[data-slot=checkbox]")?.focus();
  };

  const barActions = (
    <>
      {shownTab === "posts" && selectedPostIds.length > 0 && onClearSelection && (
        <Button
          variant="ghost"
          size="xs"
          disabled={isProcessing}
          onClick={clearSelection}
          data-testid="posts-clear-selection"
          className="gap-1 text-muted-foreground hover:text-foreground pointer-coarse:h-9"
        >
          {/* A phone's bar has room for the number alone: the words ran its icons under the sheet's close. */}
          <span className="tabular-nums sm:hidden" aria-hidden>{selectedPostIds.length}</span>
          <span className="max-sm:sr-only">{formatMessage({ id: "post_studio.header.selected_count", defaultMessage: "{count} selected" }, { count: selectedPostIds.length })}</span>
          <X className="size-3.5" aria-hidden />
          <span className="sr-only">{formatMessage({ id: "chat.selected_posts.clear", defaultMessage: "Clear selection" })}</span>
        </Button>
      )}
      {/* An empty board's history button is the header's (StudioPostsHeaderActions). */}
      {postCount > 0 && <Tooltip>
        <TooltipTrigger asChild>
          <Button
            variant="ghost"
            size="icon-xs"
            onClick={openHistory}
            aria-label={formatMessage({ id: "post_studio.history.label", defaultMessage: "Post history" })}
            className={cn(
              "text-muted-foreground hover:text-foreground",
              hasArchivedPosts && "text-spot-text"
            )}
          >
            <History className="size-5" strokeWidth={1.5} />
          </Button>
        </TooltipTrigger>
        <TooltipContent>{formatMessage({ id: "post_studio.history.label", defaultMessage: "Post history" })}</TooltipContent>
      </Tooltip>}
      {onRemoveOtherPosts && shownTab === "posts" && selectedPostIds.length > 0 && selectedPostIds.length < postCount && (
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              variant="ghost"
              size="icon-xs"
              disabled={isProcessing}
              onClick={onRemoveOtherPosts}
              aria-label={formatMessage({ id: "post_studio.header.remove_others", defaultMessage: "Remove other posts" })}
              className="text-muted-foreground hover:text-block-text"
            >
              <ListX className="size-5" strokeWidth={1.5} />
            </Button>
          </TooltipTrigger>
          <TooltipContent>{formatMessage({ id: "post_studio.header.remove_others", defaultMessage: "Remove other posts" })}</TooltipContent>
        </Tooltip>
      )}
    </>
  );

  return (
    <>
      <StudioWorkPanel
        tab={shownTab}
        onTabChange={onTabChange}
        postCount={postCount}
        posts={
          // The e2e page object finds the board by this testid (e2e/pages/ChatPage.ts).
          <div ref={boardRef} data-testid="session-posts-panel">
            {postCount === 0 ? (
              <EmptyBoardNote hasArchivedPosts={hasArchivedPosts} onOpenHistory={openHistory} />
            ) : (
              <SessionPostsCardList {...panelProps} />
            )}
          </div>
        }
        plan={(visible) => renderPlan(shownTab === "plan" && visible)}
        media={(visible) => (shownTab === "media" && visible ? renderMedia() : null)}
        mediaCount={mediaCount}
        barActions={barActions}
        columnToggle={onHideColumn && <WorkColumnToggle column={{ tab: shownTab, open: true }} postCount={postCount} onToggle={onHideColumn} />}
        desktopOpen={columnOpen}
        sheetOpen={sheetOpen}
        sheetPeek={sheetPeek}
        onSheetOpenChange={onSheetOpenChange}
        reveal={reveal}
        newPost={newPost}
        busy={isProcessing}
      />

      <HistorySheet
        open={historyOpen}
        onOpenChange={(open) => !open && closeHistory()}
        sessionId={sessionId}
        archivedPosts={archivedPosts}
        peek={historyPeeking}
        onRestoreComplete={onRestoreComplete}
      />
    </>
  );
}

/** The Posts tab of an empty board: why it is empty and where earlier posts are. */
function EmptyBoardNote({ hasArchivedPosts, onOpenHistory }: { hasArchivedPosts: boolean; onOpenHistory: () => void }) {
  const { formatMessage } = useIntl();
  return (
    <div data-testid="studio-posts-empty" className="flex flex-col items-center gap-3 px-4 py-12 text-center">
      <p className="text-sm text-ink">
        {formatMessage({ id: "studio.work.posts_empty_title", defaultMessage: "No posts on this board yet" })}
      </p>
      <p className="max-w-xs text-sm text-dim">
        {hasArchivedPosts
          ? formatMessage({
              id: "studio.work.posts_empty_archived",
              defaultMessage: "Ask in the chat to write a post and it appears here. Earlier posts of this project are in the history.",
            })
          : formatMessage({
              id: "studio.work.posts_empty_body",
              defaultMessage: "Ask in the chat to write a post and it appears here.",
            })}
      </p>
      {hasArchivedPosts && (
        <Button type="button" variant="outline" size="sm" onClick={onOpenHistory}>
          <History className="size-4" strokeWidth={1.5} />
          {formatMessage({ id: "post_studio.history.label", defaultMessage: "Post history" })}
        </Button>
      )}
    </div>
  );
}

const COLUMN_TOGGLE_ATTR = "data-work-column-toggle";

/**
 * The docked column's one toggle, in the same corner of the page in both states: closed, at the
 * chat header's right end; open, at the column's own bar's right end.
 */
function WorkColumnToggle({ column, postCount, onToggle, className }: {
  column: WorkColumn;
  postCount: number;
  onToggle: () => void;
  className?: string;
}) {
  const { formatMessage } = useIntl();
  const empty = postCount === 0;
  // The toggle names the tab the column shows, or the Plan a closed empty board's toggle opens.
  const desktopOpen = column.open;
  const planToggle = desktopOpen ? column.tab === "plan" : empty && column.tab !== "media";
  const mediaToggle = column.tab === "media";
  const toggleLabel = mediaToggle
    ? (desktopOpen
        ? formatMessage({ id: "studio.project.hide_media_panel", defaultMessage: "Hide media" })
        : formatMessage({ id: "studio.project.show_media_panel", defaultMessage: "Show media" }))
    : planToggle
    ? (desktopOpen
        ? formatMessage({ id: "studio.project.hide_plan_panel", defaultMessage: "Hide plan" })
        : formatMessage({ id: "studio.project.show_plan_panel", defaultMessage: "Show plan" }))
    : (desktopOpen
        ? formatMessage({ id: "studio.project.hide_posts_panel", defaultMessage: "Hide posts panel" })
        : formatMessage({ id: "studio.project.show_posts_panel", defaultMessage: "Show posts panel" }));
  const toggle = (event: MouseEvent) => {
    onToggle();
    // By keyboard (no click count): the pressed button goes away, so the focus moves to the one that took its place.
    if (event.detail === 0) {
      // The opening column takes no focus until its visibility transition has started: a few frames are tried.
      const moveFocus = (framesLeft: number) => requestAnimationFrame(() => {
        const next = [...document.querySelectorAll<HTMLElement>(`[${COLUMN_TOGGLE_ATTR}]`)].find((el) => !el.closest("[inert]"));
        next?.focus({ preventScroll: true });
        if (framesLeft > 0 && (!next || document.activeElement !== next)) moveFocus(framesLeft - 1);
      });
      moveFocus(10);
    }
  };
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          variant="ghost"
          size="icon"
          aria-label={toggleLabel}
          onClick={toggle}
          {...{ [COLUMN_TOGGLE_ATTR]: "" }}
          className={cn("relative text-muted-foreground hover:bg-transparent hover:text-foreground", className)}
        >
          <PanelRight className="size-5" strokeWidth={1.5} />
          {!desktopOpen && !empty && (
            <span className="absolute -top-0.5 -right-0.5 flex items-center justify-center min-w-[16px] h-[16px] rounded-full px-1 bg-accent text-accent-foreground font-mono text-[10px] tabular-nums">
              {postCount}
            </span>
          )}
        </Button>
      </TooltipTrigger>
      <TooltipContent>
        {planToggle || mediaToggle
          ? toggleLabel
          : desktopOpen
            ? formatMessage({ id: "studio.project.hide_posts", defaultMessage: "Hide posts" })
            : formatMessage({ id: "studio.project.show_posts", defaultMessage: "Show posts" })}
      </TooltipContent>
    </Tooltip>
  );
}

/** Header controls for the posts workspace: the sheet's button and, while the docked column is closed, its toggle. */
export function StudioPostsHeaderActions({
  postCount,
  sheetOpen,
  onSheetOpenChange,
  column,
  onToggleDesktop,
}: {
  postCount: number;
  sheetOpen: boolean;
  onSheetOpenChange: (open: boolean) => void;
  /** The desktop column as the panel shows it (workColumn). */
  column: WorkColumn;
  onToggleDesktop: () => void;
}) {
  const { hasArchivedPosts, openHistory } = useHistory();
  const { formatMessage } = useIntl();
  // No post on the board: the panel holds the Plan (the accounts' week).
  const empty = postCount === 0;
  const postsTab = empty
    ? formatMessage({ id: "studio.work.tab_plan", defaultMessage: "Plan" })
    : formatMessage({ id: "studio.project.posts_tab", defaultMessage: "Posts ({count})" }, { count: postCount });
  return (
    <>
      {empty && hasArchivedPosts && (
        <Button
          variant="ghost"
          size="icon"
          aria-label={formatMessage({ id: "post_studio.history.label", defaultMessage: "Post history" })}
          onClick={openHistory}
        >
          <History className="size-5" strokeWidth={1.5} />
        </Button>
      )}
      {/* Until the column docks: one button that opens the posts sheet. The
          sheet covers this corner while open, and closing it is the way back to
          the chat — so no "Conversation" tab (unclear what it did). */}
      <Button
        variant="ghost"
        size="icon"
        aria-label={postsTab}
        className={cn("relative text-muted-foreground hover:bg-transparent hover:text-foreground", SPLIT_HIDE)}
        aria-haspopup="dialog"
        aria-expanded={sheetOpen}
        onClick={() => onSheetOpenChange(true)}
      >
        <PanelRight className="size-5" strokeWidth={1.5} />
        {!empty && (
          <span className="absolute -top-0.5 -right-0.5 flex items-center justify-center min-w-[16px] h-[16px] rounded-full px-1 bg-accent text-accent-foreground font-mono text-[10px] tabular-nums">
            {postCount}
          </span>
        )}
      </Button>
      {/* Open, the column holds its own toggle, at its bar's right end. */}
      {!column.open && <WorkColumnToggle column={column} postCount={postCount} onToggle={onToggleDesktop} className={cn("hidden", SPLIT_SHOW_INLINE_FLEX)} />}
    </>
  );
}
