"use client";

import { useCallback, useEffect, useRef, type ReactNode } from "react";
import Link from "next/link";
import { AlertTriangle, Loader2, Search, X } from "lucide-react";
import { useIntl } from "react-intl";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Tabs, TabsContent } from "@/components/ui/tabs";
import { cn } from "@/lib/utils";
import { ConnectorInsightsProfileHeader } from "./ConnectorInsightsProfileHeader";
import { PostItem, PostSkeletonRows, ReplyItem } from "./ConnectorPostItem";
import { InsightsTabStrip } from "./InsightsTabStrip";
import { DATA_TAB_LABEL } from "./data/dataPageText";
import { PUBLIC_ONLY_TEXT, sharesPublicOnly } from "./data/publicOnlyText";
import type { ConnectorDetailResponse, ThreadsPost } from "@/types/connector";

/** The two feeds this view renders. Matches `AccountDataStream` on the API. */
export type InsightsStream = "posts" | "replies";

type PerStream<T> = { posts: T; replies: T };

function RepliesReconnectPrompt() {
  const intl = useIntl();
  return (
    <div className="px-5 py-12">
      <div className="mx-auto flex max-w-sm flex-col items-center gap-3 text-center">
        <div className="flex size-10 items-center justify-center bg-wait/10 text-[color-mix(in_srgb,var(--wait)_70%,var(--ink))]">
          <AlertTriangle className="size-5" />
        </div>
        <p className="text-sm text-muted-foreground">
          {intl.formatMessage({
            id: "connectors.insights.reconnect_replies",
            defaultMessage: "Reconnect your Threads channel to see your replies — we need permission to read them.",
          })}
        </p>
        <Button asChild size="sm">
          <Link href="/settings/channels">
            {intl.formatMessage({ id: "connectors.insights.reconnect", defaultMessage: "Reconnect" })}
          </Link>
        </Button>
      </div>
    </div>
  );
}

/**
 * Fires `onLoadMore` when scrolled into view (with a lookahead margin).
 * Exported for the extra tabs that page a feed of their own (received replies).
 */
export function LoadMoreSentinel({
  onLoadMore,
  loading,
}: {
  onLoadMore: () => void;
  loading: boolean;
}) {
  const ref = useRef<HTMLDivElement>(null);
  // The callback lives in a ref so the observer is built ONCE. Callers pass a
  // fresh inline arrow every render (their own `onLoadMore` closes over hook
  // state that changes identity each render), and re-creating the observer
  // re-fires it immediately while the sentinel is still on screen — a tight
  // fetch loop whenever a page comes back without advancing the cursor.
  const onLoadMoreRef = useRef(onLoadMore);
  useEffect(() => {
    onLoadMoreRef.current = onLoadMore;
  }, [onLoadMore]);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting))
          onLoadMoreRef.current();
      },
      { rootMargin: "400px" },
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  return (
    <div ref={ref} className="flex justify-center py-4">
      {loading && (
        <Loader2 className="size-4 animate-spin text-muted-foreground" />
      )}
    </div>
  );
}

export interface InsightsSearch {
  /** The RAW input value — never the debounced one, or the field lags. */
  value: string;
  onChange: (value: string) => void;
  /** A request for the settled value is in flight. */
  pending?: boolean;
  /**
   * Optional. The default names the two content feeds, which is wrong the
   * moment a surface adds a tab of a different kind — the account Data page's
   * Replies to your posts tab searches through the same field.
   */
  placeholder?: string;
}

/**
 * A tab this view does not own: the caller supplies the label and the body.
 *
 * Additive, and every existing caller passes none. The account Data page
 * mounts its Replies to your posts list this way — a list with its own rows
 * that shares nothing with the post feed but the tab bar and the search box.
 */
export interface InsightsExtraTab {
  id: string;
  /** The bare name — the count goes in `count`, rendered lighter than the label. */
  label: string;
  count?: number;
  /** Rendered directly under the tab list, inside the panel. */
  content: ReactNode;
  /** A coverage line, like `coverage.posts`. */
  coverage?: ReactNode;
}

/**
 * Filters both streams at once, so switching tabs keeps the search.
 *
 * Sits ABOVE the tab list and outside `TabsContent` on purpose: rendered
 * inside a tab panel it would unmount and remount on every tab switch, losing
 * focus and the caret, and it would scroll away with the feed.
 */
function InsightsSearchBar({ search }: { search: InsightsSearch }) {
  const intl = useIntl();
  return (
    <div className="mx-5 mt-4">
      <div className="relative">
        <Search
          aria-hidden
          className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
        />
        <input
          type="search"
          inputMode="search"
          value={search.value}
          onChange={(event) => search.onChange(event.target.value)}
          placeholder={
            search.placeholder ??
            intl.formatMessage({ id: "connectors.insights.search_placeholder", defaultMessage: "Search posts and replies…" })
          }
          aria-label={intl.formatMessage({ id: "connectors.insights.search_label", defaultMessage: "Search this channel's archive" })}
          data-testid="archive-search"
          className="h-9 w-full rounded-lg border border-input bg-card pl-9 pr-16 text-base md:text-sm pointer-coarse:h-11 text-foreground outline-none transition-all placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 [&::-webkit-search-cancel-button]:appearance-none"
        />
        <div className="absolute right-2 top-1/2 flex -translate-y-1/2 items-center gap-1">
          {search.pending && (
            <Loader2
              aria-hidden
              data-testid="archive-search-pending"
              className="size-4 animate-spin text-muted-foreground"
            />
          )}
          {search.value && (
            <button
              type="button"
              onClick={() => search.onChange("")}
              aria-label={intl.formatMessage({ id: "connectors.insights.clear_search", defaultMessage: "Clear search" })}
              data-testid="archive-search-clear"
              className="tap-target rounded-md p-1 pointer-coarse:p-2 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
            >
              <X className="size-3.5" />
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

interface ConnectorInsightsViewProps {
  data: ConnectorDetailResponse;
  /** The no-posts line; the default says none were found. */
  emptyTitle?: string;
  emptyHint?: string;
  /** Server-side totals when the lists are paged (the archive). */
  postsTotal?: number;
  repliesTotal?: number;
  /**
   * Per-stream paging. X walks posts and replies on independent cursors, so a
   * single shared offset (what this took before) fetched the wrong stream
   * whenever the user was on the other tab.
   */
  onLoadMore?: (kind: InsightsStream) => void;
  /** Explicit per-stream "there is another page"; falls back to totals. */
  hasMore?: Partial<PerStream<boolean>>;
  loadingMore?: boolean | Partial<PerStream<boolean>>;
  /** First-page load, per stream — renders skeleton rows instead of "empty". */
  loading?: Partial<PerStream<boolean>>;
  /**
   * Coverage line per stream, rendered under the tab list
   * (`312 posts · oldest Mar 3` / `128 replies · oldest Jan 12`). Per stream
   * because that is the only way it can name the stream you are looking at.
   */
  coverage?: Partial<PerStream<ReactNode>>;
  /**
   * A control at the right end of the open tab's coverage line — the X
   * archive's "Refresh". The caller passes the one for the tab it controls.
   */
  coverageAction?: ReactNode;
  /**
   * Free-text archive search. Omitted on platforms whose feed is a connect-time
   * snapshot rather than a queryable archive — only X has one to search.
   */
  search?: InsightsSearch;
  errors?: Partial<PerStream<boolean>>;
  /** Extra tabs beside Posts and Replies. Empty for every caller but the X archive. */
  extraTabs?: InsightsExtraTab[];
  /**
   * Controlled tab. Omitted, the view keeps its own state and opens on Posts —
   * which is every caller that does not need to be jumped INTO a tab from
   * somewhere else (the Data drawer's header tiles do).
   */
  tab?: string;
  onTabChange?: (tab: string) => void;
  /** False drops the user's own replies tab (the Data page: a refresh no longer reads them). */
  showReplies?: boolean;
}

export function ConnectorInsightsView({
  data,
  emptyTitle,
  emptyHint: emptyHintProp,
  postsTotal,
  repliesTotal,
  onLoadMore,
  hasMore,
  loadingMore = false,
  loading,
  coverage,
  coverageAction,
  search,
  errors,
  extraTabs,
  tab,
  onTabChange,
  showReplies = true,
}: ConnectorInsightsViewProps) {
  const intl = useIntl();
  const emptyHint =
    emptyHintProp ??
    intl.formatMessage({
      id: "connectors.insights.empty_hint",
      defaultMessage: "Post on Threads and retry analysis to build the writing profile.",
    });
  // Reposts are shown but rendered as reposts (original author + a "reposted"
  // label, see PostItem) so they don't look like the user's own posts. They're
  // still excluded from voice/consistency/timing analysis server-side.
  const posts: ThreadsPost[] = data.last_posts ?? [];
  const replies: ThreadsPost[] = data.last_replies ?? [];
  const loadingPosts = !!loading?.posts;
  const loadingReplies = !!loading?.replies;
  const searchTerm = search?.value.trim() ?? "";
  // A search that matches nothing must NOT collapse the view to the generic
  // "no posts" state: that state has no search field in it, so the user would
  // be stuck inside a filter with no way to clear it.
  const extras = extraTabs ?? [];
  // An extra tab is content in its own right: an account with no posts but a
  // saved followers list must still get the tab bar, or the list it paid for
  // has nowhere to render.
  const hasContent =
    posts.length > 0 ||
    replies.length > 0 ||
    loadingPosts ||
    loadingReplies ||
    extras.length > 0 ||
    !!searchTerm;

  // Stable per stream: the sentinel takes ONE callback for the life of its
  // observer, and an arrow minted in `stream()` would be a new one every render.
  const loadMorePosts = useCallback(() => onLoadMore?.("posts"), [onLoadMore]);
  const loadMoreReplies = useCallback(
    () => onLoadMore?.("replies"),
    [onLoadMore],
  );

  const busy = (kind: InsightsStream) =>
    typeof loadingMore === "boolean" ? loadingMore : !!loadingMore?.[kind];
  const more = (kind: InsightsStream) => {
    if (!onLoadMore) return false;
    if (hasMore?.[kind] !== undefined) return !!hasMore[kind];
    const total = kind === "posts" ? postsTotal : repliesTotal;
    const shown = kind === "posts" ? posts.length : replies.length;
    return total !== undefined && shown < total;
  };

  // Threads reply insights need the read-replies scope. We can only trust that
  // replies are fully available when permission is confirmed granted; `false`
  // (denied) OR null/undefined (unknown — e.g. connections predating the
  // reply-scope rollout) both mean "reconnect to enable replies".
  const threadsReplyBlocked =
    data.platform === "threads" && data.reply_permission !== true;

  // The line renders for an action alone too: an empty stream has no coverage
  // text but can still be refreshed.
  const coverageRow = (text: ReactNode | undefined) => {
    const line = text ? (
      <p
        className={cn(
          "text-xs text-muted-foreground",
          coverageAction ? "min-w-0" : "mx-5 mt-2",
        )}
      >
        {text}
      </p>
    ) : null;
    if (!coverageAction) return line;
    return (
      <div className="mx-5 mt-2 flex min-h-6 items-center justify-between gap-2">
        {line ?? <span />}
        <div className="shrink-0">{coverageAction}</div>
      </div>
    );
  };

  const noMatches = (what: "posts" | "replies") => (
    <div
      className="space-y-3 px-5 py-12 text-center"
      data-testid="archive-search-empty"
    >
      <p className="text-sm text-muted-foreground">
        {what === "posts"
          ? intl.formatMessage(
              { id: "connectors.insights.no_posts_match", defaultMessage: "No posts match “{term}”." },
              { term: searchTerm },
            )
          : intl.formatMessage(
              { id: "connectors.insights.no_replies_match", defaultMessage: "No replies match “{term}”." },
              { term: searchTerm },
            )}
      </p>
      <Button variant="outline" size="sm" onClick={() => search?.onChange("")}>
        {intl.formatMessage({ id: "connectors.insights.clear_search", defaultMessage: "Clear search" })}
      </Button>
    </div>
  );

  // TikTok reads public videos only: its empty list says so, never a 90-day or
  // Threads hint that reads as broken for a private account.
  const publicOnly = sharesPublicOnly(data.platform);
  const postsEmptyState = searchTerm ? (
    noMatches("posts")
  ) : (
    <div className="text-center py-12 px-5 space-y-2" data-testid={publicOnly ? "posts-empty-public-only" : undefined}>
      <p className="text-sm text-muted-foreground">
        {publicOnly
          ? intl.formatMessage(PUBLIC_ONLY_TEXT.title)
          : emptyTitle ??
            intl.formatMessage({ id: "connectors.insights.no_posts", defaultMessage: "No posts found for this channel." })}
      </p>
      <p className="text-xs text-muted-foreground">
        {publicOnly ? intl.formatMessage(PUBLIC_ONLY_TEXT.hint) : emptyHint}
      </p>
    </div>
  );

  const stream = (
    kind: InsightsStream,
    items: ThreadsPost[],
    isLoading: boolean,
    empty: ReactNode,
  ) => {
    if (items.length === 0 && isLoading) return <PostSkeletonRows />;
    if (items.length === 0) return errors?.[kind] ? null : empty;
    return (
      <div className="divide-y divide-border">
        {items.map((item) =>
          kind === "posts" ? (
            <PostItem
              key={item.id}
              post={item}
              avatarUrl={data.platform_avatar_url}
              username={data.platform_username}
              platform={data.platform}
            />
          ) : (
            <ReplyItem
              key={item.id}
              reply={item}
              avatarUrl={data.platform_avatar_url}
              username={data.platform_username}
              platform={data.platform}
            />
          ),
        )}
        {more(kind) && onLoadMore && (
          <LoadMoreSentinel
            onLoadMore={kind === "posts" ? loadMorePosts : loadMoreReplies}
            loading={busy(kind)}
          />
        )}
      </div>
    );
  };

  return (
    <Card>
      <CardContent className="p-0">
        <ConnectorInsightsProfileHeader data={data} />

        <div className="border-t" />

        {hasContent ? (
          <Tabs
            defaultValue="posts"
            value={tab}
            onValueChange={onTabChange}
            className="w-full"
          >
            {search && <InsightsSearchBar search={search} />}
            {/* Every tab is counted — an uncounted one beside counted ones reads
                as empty. The strip fits its container and scrolls inside it. */}
            <InsightsTabStrip
              active={tab}
              tabs={[
                { id: "posts", label: intl.formatMessage(DATA_TAB_LABEL.posts), count: postsTotal ?? posts.length },
                ...(showReplies
                  ? [
                      {
                        id: "replies",
                        label: intl.formatMessage(DATA_TAB_LABEL.replies),
                        count: repliesTotal ?? replies.length,
                      },
                    ]
                  : []),
                ...extras.map(({ id, label, count }) => ({ id, label, count })),
              ]}
            />

            <TabsContent value="posts" className="mt-0">
              {coverageRow(coverage?.posts)}
              {stream("posts", posts, loadingPosts, postsEmptyState)}
            </TabsContent>

            {showReplies && (
            <TabsContent value="replies" className="mt-0">
              {coverageRow(coverage?.replies)}
              {stream(
                "replies",
                replies,
                loadingReplies,
                threadsReplyBlocked ? (
                  <RepliesReconnectPrompt />
                ) : searchTerm ? (
                  noMatches("replies")
                ) : (
                  <div className="text-center py-12 px-5">
                    <p className="text-sm text-muted-foreground">
                      {intl.formatMessage({ id: "connectors.insights.no_replies", defaultMessage: "No replies yet." })}
                    </p>
                  </div>
                ),
              )}
            </TabsContent>
            )}

            {extras.map((extra) => (
              <TabsContent key={extra.id} value={extra.id} className="mt-0">
                {coverageRow(extra.coverage)}
                {extra.content}
              </TabsContent>
            ))}
          </Tabs>
        ) : errors?.posts ? null : (
          postsEmptyState
        )}
      </CardContent>
    </Card>
  );
}
