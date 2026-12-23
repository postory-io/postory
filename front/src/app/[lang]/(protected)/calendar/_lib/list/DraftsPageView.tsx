"use client";

import type { ReactNode } from "react";
import { Loader2, Plus } from "lucide-react";
import { FormattedMessage, useIntl } from "react-intl";
import { Button } from "@/components/ui/button";
import { AlertDialog, AlertDialogContent, AlertDialogFooter, AlertDialogTitle, AlertDialogDescription } from "@/components/ui/alert-dialog";
import { PostCard } from "@/components/post/PostCard";
import { PostsByDateList } from "@/components/post/PostsByDateList";
import { ScheduledPostsList } from "@/components/post/ScheduledPostsList";
import { PostsEmptyState, PostsNoSearchResults } from "@/components/post/PostsEmptyState";
import { CreatePostModal } from "@/components/post/CreatePostModal";
import { useCreatePostModal } from "@/components/post/useCreatePostModal";
import { cn } from "@/lib/utils";
import type { Post } from "@/types/post";
import { CalendarLoading } from "@/components/calendar/CalendarLoading";
import { CalendarLoadError } from "@/components/calendar/CalendarLoadError";
import { DraftsTopBar } from "./DraftsTopBar";
import { PostListRow } from "./PostListRow";
import { listCardVocabulary, type ListTab } from "./listCardVocabulary";
import type { useDraftsController } from "./useDraftsController";

/** A tab's first load. */
const LOADING = <CalendarLoading />;

type Controller = ReturnType<typeof useDraftsController>;

interface DraftPostCollectionProps extends Pick<Controller,
  "posts" | "focusedPostId" | "loadPosts" | "connectors" | "scheduledPostsMap" | "density"> {
  /** The open view; All and Published hold posts of every status, so each card takes its post's own. */
  view: "all" | "drafts" | "published" | "archived";
}

/** Published posts group by the day they last went out. */
const PUBLISHED_AT = (post: Post) => post.publishedAt ?? post.createdAt;
/** All: the day each post goes out, the server's own sort and page key (`list_at`), so a day's
 *  header is its cards' day and never repeats across pages. */
const LIST_AT = (post: Post) => post.listAt ?? post.eventDate ?? post.createdAt;
/** Drafts and Archive: the day each is planned for (`event_date`, the server's sort and page key
 *  there), the day All puts it under — never the day it was added. */
const PLANNED_AT = (post: Post) => post.eventDate ?? post.createdAt;

/** Every view but Scheduled: the posts grouped by day, as cards or compact rows. */
function DraftPostCollection({ posts, focusedPostId, loadPosts, connectors,
  scheduledPostsMap, density, view }: DraftPostCollectionProps) {
  const mixed = view === "all" || view === "published";
  const renderItem = (post: Post) => {
    const currentStatus = mixed ? post.status : view === "drafts" ? "draft" : view;
    // The status words: the tab's, or (All) the post's own — a post that went out is archived.
    const tab: ListTab = view === "all"
      ? (post.status === "draft" || post.status === "scheduled" ? post.status : "archived")
      : view === "drafts" ? "draft" : view;
    const rows = scheduledPostsMap.get(post.id);
    return (
      <div key={post.id} id={`post-${post.id}`}
        className={cn(density === "compact" && "*:rounded-[inherit]", focusedPostId === post.id && "animate-glow-focus")}>
        {density === "compact" ? (
          <PostListRow post={post} tab={tab} currentStatus={currentStatus} rows={rows}
            connectors={connectors} onPostChange={loadPosts} />
        ) : (
          <PostCard post={post} currentStatus={currentStatus} onPostChange={loadPosts}
            connectors={connectors} scheduledPosts={rows}
            vocabulary={listCardVocabulary(post, rows, connectors, tab)} />
        )}
      </div>
    );
  };
  return (
    <PostsByDateList posts={posts} renderItem={renderItem} compact={density === "compact"}
      dateOf={view === "published" ? PUBLISHED_AT : view === "all" ? LIST_AT : PLANNED_AT} />
  );
}

interface DraftsPageViewProps {
  controller: Controller;
  /** The page's Calendar | List toggle, the list row's last control. */
  modeToggle: ReactNode;
}

/**
 * The Calendar page's list mode: All · Drafts · Scheduled · Published · Failed ·
 * Archive from the row's status dropdown, always grouped by day, as cards edited in place or as
 * compact rows (the Drafts page until). One body for every
 * view: the first load, the empty states, the posts, the next page.
 */
export function DraftsPageView({ controller, modeToggle }: DraftsPageViewProps) {
  const intl = useIntl();
  const { statusParam, handleTabChange, tabCounts, isLoading, isRefetching, posts, setIsRemoveAllOpen,
    toolbarProps, scheduledPostsMap, connectors, loadPosts, setIsAddOpen, density, focusedPostId,
    hasActiveFilter, queryParam, filteredAccountLabel, clearAllFilters, hasMore, loadMoreRef,
    isLoadingMore, loadError, loadMore, loadMoreFailed, canRemoveAll, isRemoveAllOpen, isRemovingAll, handleRemoveAll, isAddOpen,
    setInitialPostContent, setRepurposedPost, filterConnectionId, initialPostContent, repurposedPost } = controller;
  const compact = density === "compact";
  // A draft started from a Set opens here in edit mode (the compose modal closes on it).
  const setDraft = useCreatePostModal(loadPosts, "other");
  const nextPage = hasMore && (loadMoreFailed ? (
    <div role="alert" data-testid="posts-more-error" className="flex flex-wrap items-center justify-center gap-3 py-4 text-sm text-muted-foreground">
      <FormattedMessage id="drafts.load_more_failed" defaultMessage="Couldn't load more posts" />
      <Button variant="outline" size="sm" onClick={() => void loadMore()}>
        <FormattedMessage id="calendar.load_error.retry" defaultMessage="Retry" />
      </Button>
    </div>
  ) : (
    <div ref={loadMoreRef} className="flex justify-center py-4">
      {isLoadingMore && <Loader2 className="size-5 animate-spin text-muted-foreground" />}
    </div>
  ));
  let body: ReactNode;
  if (isLoading) body = LOADING;
  else if (loadError) {
    body = (
      <CalendarLoadError
        testId="posts-load-error"
        title={intl.formatMessage({ id: "calendar.select_post.load_failed", defaultMessage: "Couldn't load posts" })}
        onRetry={() => void loadPosts()}
      />
    );
  }
  else if (statusParam === "scheduled" || statusParam === "failed") {
    // Scheduled and Failed: grouped by the day each delivery goes (went) out; their own empty states.
    body = (
      <>
        <ScheduledPostsList
          variant={statusParam}
          posts={posts}
          scheduledPostsMap={scheduledPostsMap}
          connectors={connectors}
          onPostChange={loadPosts}
          onCreatePost={() => setIsAddOpen(true)}
          renderCompactRow={compact ? (post) => (
            <PostListRow post={post} tab="scheduled"
              currentStatus={post.status === "draft" || post.status === "archived" ? post.status : "scheduled"}
              rows={scheduledPostsMap.get(post.id)} connectors={connectors} onPostChange={loadPosts} />
          ) : undefined}
          focusedPostId={focusedPostId}
          hasActiveFilter={hasActiveFilter}
          query={queryParam}
          filteredAccountLabel={filteredAccountLabel}
          onClearFilters={clearAllFilters}
          vocabularyOf={(post) => listCardVocabulary(post, scheduledPostsMap.get(post.id), connectors, "scheduled")}
        />
        {nextPage}
      </>
    );
  } else if (posts.length === 0) {
    body = hasActiveFilter
      ? <PostsNoSearchResults query={queryParam || undefined} onClear={clearAllFilters} />
      : <PostsEmptyState variant={statusParam === "drafts" ? "draft" : statusParam} onCreatePost={() => setIsAddOpen(true)} />;
  } else {
    body = (
      <>
        <DraftPostCollection {...controller} view={statusParam} />
        {nextPage}
      </>
    );
  }
  // pb-28 clears the fixed 48px FAB (+24px inset) while the shell owns the
  // scroll container below md.
  return (
    <div className={cn("w-full px-4 pb-28 md:pb-8", isLoading && "flex min-h-0 flex-1 flex-col pb-0 md:pb-0")}>
      <DraftsTopBar
        status={statusParam}
        onStatusChange={handleTabChange}
        {...tabCounts}
        modeToggle={modeToggle}
        onRemoveAll={canRemoveAll ? () => setIsRemoveAllOpen(true) : undefined}
        {...toolbarProps}
      />
      <div
        data-testid="posts-list-body"
        data-view={statusParam}
        // A refetch (a search, a filter, a tab's reload) dims what shows until it lands; no spinner.
        aria-busy={isRefetching || undefined}
        className={cn("pt-2 transition-opacity duration-200", isLoading && "flex min-h-0 flex-1 flex-col",
          isRefetching && "opacity-60")}
      >
        {body}
      </div>

      {/* Floating Add Post Button */}
      <Button
          variant="accent"
          size="icon-lg"
          onClick={() => setIsAddOpen(true)}
          className="fixed bottom-[calc(1.5rem+var(--cookie-banner-reserve,0px))] right-6 z-50 shadow-float"
          aria-label={intl.formatMessage({ id: "drafts.add_post", defaultMessage: "Add post" })}
        >
          <Plus className="size-5" />
      </Button>

      {/* Remove All Archived Confirmation */}
      <AlertDialog open={isRemoveAllOpen} onOpenChange={setIsRemoveAllOpen}>
        <AlertDialogContent>
          <AlertDialogTitle>
            <FormattedMessage id="drafts.remove_all.title" defaultMessage="Remove All Archived Posts" />
          </AlertDialogTitle>
          <AlertDialogDescription>
            <FormattedMessage
              id="drafts.remove_all.every_page"
              defaultMessage="This deletes every post in your Archive for good, also the ones further down that haven't loaded yet. It can't be undone."
            />
          </AlertDialogDescription>
          <AlertDialogFooter>
            <Button variant="outline" onClick={() => setIsRemoveAllOpen(false)}>
              <FormattedMessage id="posts.card.cancel" defaultMessage="Cancel" />
            </Button>
            <Button variant="destructive" onClick={handleRemoveAll} disabled={isRemovingAll}>
              {isRemovingAll && <Loader2 className="size-4 animate-spin mr-1.5" />}
              <FormattedMessage id="drafts.remove_all.confirm" defaultMessage="Remove All" />
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {/* Create Post Modal.
          Right panel always shows Event date + optional Publish schedule.
          initialScheduleMode only biases the initial primary button / prefill for the Scheduled tab.
          (After decoupling: selecting a post account on the left no longer auto-checks it
          in the schedule section; the event date pill and Save as Draft path stay available
          for pure draft+event use even when an account is chosen for the post content.) */}
      <CreatePostModal
        open={isAddOpen}
        onOpenChange={(v) => {
          setIsAddOpen(v)
          if (!v) {
            setInitialPostContent(undefined)
            setRepurposedPost(undefined)
          }
        }}
        connectors={connectors}
        filterConnectionId={filterConnectionId}
        onPostCreated={loadPosts}
        initialContent={initialPostContent}
        initialPost={repurposedPost}
        initialScheduleMode={statusParam === "scheduled"}
        onScheduledChange={loadPosts}
        onOpenPost={(postId) => { void setDraft.openEditPost(postId).catch(() => undefined); }}
      />
      {setDraft.createPostModal}
    </div>
  )
}
