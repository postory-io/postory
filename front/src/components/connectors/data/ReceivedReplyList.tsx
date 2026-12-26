"use client";

import { useMemo } from "react";
import { useIntl, type IntlShape, type MessageDescriptor } from "react-intl";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { AccountDataReceivedReply } from "@/types/accountData";
import { refreshedAtLabel } from "@/components/connectors/data/refreshTime";

import { LoadMoreSentinel } from "../ConnectorInsightsView";
import { PostSkeletonRows } from "../ConnectorPostItem";
import { ReceivedParentLine, ReceivedReplyItem } from "./ReceivedReplyItem";

/** The list's answered filter; `answered` / `answer` on the request derive from it. */
export type ReceivedFilter = "all" | "unanswered" | "answered" | "failed";

/** `GET /data/content`'s `answered` for a filter — omitted for All and Failed. */
export function answeredParam(filter: ReceivedFilter): boolean | undefined {
  if (filter === "all" || filter === "failed") return undefined;
  return filter === "answered";
}

/**
 * `GET /data/content`'s `answer` for a filter. "Failed to send" lists replies
 * whose shown answer failed — answered or not on X, so `answered` stays All.
 */
export function answerParam(filter: ReceivedFilter): "failed" | undefined {
  return filter === "failed" ? "failed" : undefined;
}

/** `?answer=failed` (Home's failed-replies row) seeds the Failed filter. */
export function receivedFilterFromQuery(answer: string | null): ReceivedFilter {
  return answer === "failed" ? "failed" : "all";
}

const FILTERS: { value: ReceivedFilter; label: MessageDescriptor }[] = [
  { value: "all", label: { id: "connectors.received.filter_all", defaultMessage: "All" } },
  { value: "unanswered", label: { id: "connectors.received.filter_unanswered", defaultMessage: "Unanswered" } },
  { value: "answered", label: { id: "connectors.received.filter_answered", defaultMessage: "Answered" } },
  { value: "failed", label: { id: "connectors.received.filter_failed", defaultMessage: "Failed to send" } },
];

export interface ReceivedReplyListProps {
  items: AccountDataReceivedReply[];
  loading: boolean;
  loadingMore: boolean;
  hasMore: boolean;
  error: Error | null;
  onRetry: () => void;
  onLoadMore: () => void;
  /** The settled search term, for the "nothing matched" copy. */
  searching: string;
  onClearSearch: () => void;
  filter: ReceivedFilter;
  onFilterChange: (filter: ReceivedFilter) => void;
  ownAvatarUrl: string | null;
  ownUsername: string | null;
  /** The channel's network: what its links name. */
  platform: string | null;
  /** When the channel was last refreshed: an empty list then says none came in, not "after a refresh". */
  refreshedAt?: string | null;
}

/** Consecutive rows under the same parent — one quote line per run. */
function runsByParent(items: AccountDataReceivedReply[]) {
  const runs: { parent: AccountDataReceivedReply["in_reply_to"]; rows: AccountDataReceivedReply[] }[] = [];
  for (const item of items) {
    const last = runs[runs.length - 1];
    // An unknown parent (null id) never joins a run: two unknowns are not one post.
    if (last && item.in_reply_to.id && last.parent.id === item.in_reply_to.id) last.rows.push(item);
    else runs.push({ parent: item.in_reply_to, rows: [item] });
  }
  return runs;
}

/**
 * The "Replies to your posts" tab of the Data page.
 *
 * A feed, not a roster: it pages on the same `(posted_at, id)` keyset as Posts
 * and Your replies (`useAccountDataContent`), so it reuses their skeleton and
 * their scroll sentinel. It is an extra tab rather than a third built-in feed of
 * `ConnectorInsightsView` because its rows are someone else's writing with an
 * answered state — nothing that view's post renderer knows about.
 *
 * The All / Unanswered / Answered filter is server-side (`answered=`), so the
 * cursor walks the filtered set. It carries no counts: the summary has none per
 * answered state, and a page's coverage counts only the filter it was read for.
 */
export function ReceivedReplyList(props: ReceivedReplyListProps) {
  return (
    <div>
      <FilterBar filter={props.filter} onChange={props.onFilterChange} />
      <Body {...props} />
    </div>
  );
}

function FilterBar({
  filter,
  onChange,
}: {
  filter: ReceivedFilter;
  onChange: (filter: ReceivedFilter) => void;
}) {
  const intl = useIntl();
  return (
    <div
      role="group"
      aria-label={intl.formatMessage({ id: "connectors.received.filter_label", defaultMessage: "Show replies" })}
      data-testid="received-filter"
      className="scrollbar-hide mx-5 mt-3 inline-flex h-8 max-w-[calc(100%-2.5rem)] items-center gap-0.5 overflow-x-auto rounded-md border border-border p-0.5 pointer-coarse:h-11"
    >
      {FILTERS.map((option) => {
        const active = option.value === filter;
        return (
          <button
            key={option.value}
            type="button"
            aria-pressed={active}
            data-testid={`received-filter-${option.value}`}
            onClick={() => onChange(option.value)}
            className={cn(
              "inline-flex h-full shrink-0 cursor-pointer items-center whitespace-nowrap rounded-sm px-2.5 text-xs font-medium transition-colors max-sm:px-1.5",
              active
                ? "bg-muted text-foreground"
                : "text-foreground-tertiary hover:bg-muted/50 hover:text-foreground",
            )}
          >
            {intl.formatMessage(option.label)}
          </button>
        );
      })}
    </div>
  );
}

/** `No unanswered replies to your posts match “term”.` — the filter named, in the app locale. */
function searchEmptyText(intl: IntlShape, filter: ReceivedFilter, term: string): string {
  switch (filter) {
    case "unanswered":
      return intl.formatMessage(
        { id: "connectors.received.no_match_unanswered", defaultMessage: "No unanswered replies to your posts match “{term}”." },
        { term },
      );
    case "answered":
      return intl.formatMessage(
        { id: "connectors.received.no_match_answered", defaultMessage: "No answered replies to your posts match “{term}”." },
        { term },
      );
    case "failed":
      return intl.formatMessage(
        { id: "connectors.received.no_match_failed", defaultMessage: "No failed replies to your posts match “{term}”." },
        { term },
      );
    default:
      return intl.formatMessage(
        { id: "connectors.received.no_match", defaultMessage: "No replies to your posts match “{term}”." },
        { term },
      );
  }
}

function Body({
  items,
  loading,
  loadingMore,
  hasMore,
  error,
  onRetry,
  onLoadMore,
  searching,
  onClearSearch,
  filter,
  onFilterChange,
  ownAvatarUrl,
  ownUsername,
  platform,
  refreshedAt = null,
}: ReceivedReplyListProps) {
  const intl = useIntl();
  const runs = useMemo(() => runsByParent(items), [items]);

  if (error && items.length === 0) {
    return (
      <div role="alert" className="px-5 py-10 text-center">
        <p className="text-sm text-muted-foreground">
          {intl.formatMessage({
            id: "connectors.received.load_failed",
            defaultMessage: "Couldn't load replies to your posts. Nothing has been removed.",
          })}
        </p>
        <Button variant="outline" size="sm" className="mt-3" onClick={onRetry}>
          {intl.formatMessage({ id: "connectors.data.try_again", defaultMessage: "Try again" })}
        </Button>
      </div>
    );
  }

  if (items.length === 0 && loading) return <PostSkeletonRows />;

  if (items.length === 0) {
    if (searching) {
      return (
        <div className="space-y-3 px-5 py-12 text-center" data-testid="received-search-empty">
          <p className="text-sm text-muted-foreground">
            {searchEmptyText(intl, filter, searching)}
          </p>
          <Button variant="outline" size="sm" onClick={onClearSearch}>
            {intl.formatMessage({ id: "connectors.insights.clear_search", defaultMessage: "Clear search" })}
          </Button>
        </div>
      );
    }
    if (filter !== "all") {
      return (
        <div className="space-y-3 px-5 py-12 text-center" data-testid="received-filter-empty">
          <p className="text-sm text-muted-foreground">
            {filter === "failed"
              ? intl.formatMessage({
                  id: "connectors.received.empty_failed",
                  defaultMessage: "No replies with an answer that failed to send.",
                })
              : filter === "unanswered"
                ? intl.formatMessage({
                    id: "connectors.received.empty_unanswered",
                    defaultMessage: "No unanswered replies to your posts.",
                  })
                : intl.formatMessage({
                    id: "connectors.received.empty_answered",
                    defaultMessage: "No answered replies to your posts.",
                  })}
          </p>
          <Button variant="outline" size="sm" onClick={() => onFilterChange("all")}>
            {intl.formatMessage({ id: "connectors.received.show_all", defaultMessage: "Show all" })}
          </Button>
        </div>
      );
    }
    // A refresh ran and found none: say so with its time, as the Posts tab does.
    return (
      <div className="px-5 py-12 text-center" data-testid="received-empty">
        <p className="text-sm text-muted-foreground">
          {refreshedAt
            ? intl.formatMessage({ id: "connectors.received.empty_window", defaultMessage: "No comments in the last 7 days" })
            : intl.formatMessage({ id: "connectors.received.empty", defaultMessage: "No replies to your posts saved yet." })}
        </p>
        <p className="mt-2 text-xs text-muted-foreground">
          {refreshedAt
            ? refreshedAtLabel(intl, refreshedAt)
            : intl.formatMessage({
                id: "connectors.received.empty_hint",
                defaultMessage: "Comments appear after a refresh, for posts from the last 7 days.",
              })}
        </p>
      </div>
    );
  }

  return (
    <div data-testid="received-reply-list" className="mt-1 divide-y divide-border">
      {runs.map((run) => (
        <div key={run.rows[0].id} data-testid="received-reply-group">
          <ReceivedParentLine
            parent={run.parent}
            platform={platform}
            ownAvatarUrl={ownAvatarUrl}
            ownUsername={ownUsername}
          />
          <div className="divide-y divide-border/50">
            {run.rows.map((reply) => (
              <ReceivedReplyItem key={reply.id} reply={reply} platform={platform} ownUsername={ownUsername} />
            ))}
          </div>
        </div>
      ))}
      {hasMore && <LoadMoreSentinel onLoadMore={onLoadMore} loading={loadingMore} />}
      {error && (
        <div role="alert" className="px-5 py-4 text-center">
          <Button variant="outline" size="sm" onClick={onRetry}>
            {intl.formatMessage({ id: "connectors.received.more_failed", defaultMessage: "Couldn't load more — try again" })}
          </Button>
        </div>
      )}
    </div>
  );
}
