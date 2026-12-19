"use client";

import { CalendarClock, FilePen, LayoutList, Plus, Search, Send, Trash2, TriangleAlert, Zap } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { useIntl, type MessageDescriptor } from "react-intl";

import { Button } from "@/components/ui/button";

type Variant = "all" | "draft" | "scheduled" | "published" | "failed" | "archived";

interface PostsEmptyStateProps {
  variant: Variant;
  onCreatePost?: () => void;
}

interface NoSearchResultsProps {
  /** The active text query, if any. Omit when only a non-text filter is active. */
  query?: string;
  /** Overrides the heading, e.g. "No scheduled posts for @alice". */
  title?: string;
  onClear: () => void;
}

const CONFIG: Record<
  Variant,
  {
    icon: LucideIcon;
    title: MessageDescriptor;
    description: MessageDescriptor;
    showSparkle: boolean;
    showCta: boolean;
  }
> = {
  all: {
    icon: LayoutList,
    title: { id: "posts.empty.all_title", defaultMessage: "No posts yet" },
    description: {
      id: "posts.empty.all_description",
      defaultMessage: "Your drafts, scheduled posts and published posts all land here, grouped by day. Start a new post to fill it.",
    },
    showSparkle: true,
    showCta: true,
  },
  draft: {
    icon: FilePen,
    title: { id: "posts.empty.draft_title", defaultMessage: "No drafts yet" },
    description: {
      id: "posts.empty.draft_description",
      defaultMessage:
        "Drafts live here while you shape them. Start a new post and save it as a draft to come back to later.",
    },
    showSparkle: true,
    showCta: true,
  },
  scheduled: {
    icon: CalendarClock,
    title: { id: "posts.empty.scheduled_title", defaultMessage: "Nothing scheduled" },
    description: {
      id: "posts.empty.scheduled_description",
      defaultMessage:
        "Schedule a post from a draft or straight from the composer and it'll appear here, grouped by when it goes out.",
    },
    showSparkle: false,
    showCta: true,
  },
  published: {
    icon: Send,
    title: { id: "posts.empty.published_title", defaultMessage: "Nothing published yet" },
    description: {
      id: "posts.empty.published_description",
      defaultMessage: "Posts land here once they go out, newest first.",
    },
    showSparkle: false,
    showCta: false,
  },
  failed: {
    icon: TriangleAlert,
    title: { id: "posts.empty.failed_title", defaultMessage: "Nothing failed" },
    description: {
      id: "posts.empty.failed_description",
      defaultMessage: "Posts that couldn't go out land here.",
    },
    showSparkle: false,
    showCta: false,
  },
  archived: {
    icon: Trash2,
    title: { id: "posts.empty.archived_title", defaultMessage: "No archived posts" },
    description: {
      id: "posts.empty.archived_description",
      defaultMessage: "Archived posts you remove from your active lists land here. Nothing to see for now.",
    },
    showSparkle: false,
    showCta: false,
  },
};

export function PostsEmptyState({ variant, onCreatePost }: PostsEmptyStateProps) {
  const intl = useIntl();
  const cfg = CONFIG[variant];
  const Icon = cfg.icon;

  return (
    <div className="w-full rounded-xl border border-dashed border-line2 bg-panel">
      <div className="flex min-h-[24rem] w-full flex-col items-center justify-center px-6 py-14 text-center sm:py-16">
        <div className="relative" aria-hidden>
          <div className="flex size-16 items-center justify-center rounded-lg border border-line2 bg-background">
            <Icon className="size-8 text-foreground/80" strokeWidth={1.5} />
          </div>
          {cfg.showSparkle && (
            <div
              className="absolute -bottom-1 -right-1 flex size-6 items-center justify-center text-accent-foreground"
              style={{ background: "var(--accent)" }}
            >
              <Zap className="size-3" strokeWidth={2.5} />
            </div>
          )}
        </div>

        <h2 className="mt-6 font-display text-xl sm:text-2xl font-title tracking-[-0.04em] text-ink">
          {intl.formatMessage(cfg.title)}
        </h2>
        <p className="mt-2 max-w-md text-sm text-muted-foreground leading-relaxed">
          {intl.formatMessage(cfg.description)}
        </p>

        {cfg.showCta && onCreatePost && (
          <div className="mt-7">
            <Button variant="accent" size="lg" onClick={onCreatePost} className="gap-2">
              <Plus className="size-4" />
              {intl.formatMessage({ id: "posts.empty.new_post", defaultMessage: "New post" })}
            </Button>
          </div>
        )}
      </div>
    </div>
  );
}

export function PostsNoSearchResults({ query, title, onClear }: NoSearchResultsProps) {
  const intl = useIntl();
  const hasQuery = Boolean(query);
  return (
    <div className="w-full rounded-xl border border-dashed border-line2 bg-panel">
      <div className="flex min-h-[20rem] w-full flex-col items-center justify-center px-6 py-14 text-center sm:py-16">
        <div className="flex size-14 items-center justify-center rounded-lg border border-line2 bg-background" aria-hidden>
          <Search className="size-7 text-foreground/70" strokeWidth={1.5} />
        </div>
        <h2 className="mt-5 font-display text-lg sm:text-xl font-title tracking-[-0.04em] text-ink">
          {title
            ? title
            : hasQuery
              ? intl.formatMessage(
                  { id: "posts.no_results.query_title", defaultMessage: "No posts match “{query}”" },
                  { query },
                )
              : intl.formatMessage({ id: "posts.no_results.filters_title", defaultMessage: "No posts match your filters" })}
        </h2>
        <p className="mt-2 max-w-md text-sm text-muted-foreground leading-relaxed">
          {hasQuery
            ? intl.formatMessage({
                id: "posts.no_results.query_description",
                defaultMessage: "Try a different search term, or clear the search to see all posts.",
              })
            : intl.formatMessage({
                id: "posts.no_results.filters_description",
                defaultMessage: "Try a different date range, or clear the filters to see all posts.",
              })}
        </p>
        <div className="mt-6">
          <Button variant="outline" size="sm" onClick={onClear}>
            {hasQuery
              ? intl.formatMessage({ id: "posts.search.clear", defaultMessage: "Clear search" })
              : intl.formatMessage({ id: "posts.no_results.clear_filters", defaultMessage: "Clear filters" })}
          </Button>
        </div>
      </div>
    </div>
  );
}
