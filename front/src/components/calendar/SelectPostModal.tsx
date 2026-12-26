"use client";
import * as React from "react";
import { AlertCircle, FileText, Loader2, Search, X } from "lucide-react";
import { useIntl } from "react-intl";
import { toast } from "sonner";
import {
  ResponsiveModal,
  ResponsiveModalContent,
  ResponsiveModalHeader,
  ResponsiveModalTitle,
} from "@/components/ui/responsive-modal";
import { Button } from "@/components/ui/button";
import { AccountDropdown } from "@/components/chat/dropdowns/AccountDropdown";
import { PostPickRow } from "@/components/calendar/PostPickRow";
import {
  GroupHeader,
  groupLabel,
  classifyPost,
  type GroupKey,
} from "@/components/calendar/postPickerShared";
import { useDebouncedValue } from "@/hooks/useDebouncedValue";
import { listPosts } from "@/services/posts";
import { listRowsForPosts } from "@/services/scheduled-posts";
import type { ConnectorResponse } from "@/types/connector";
import type { Post } from "@/types/post";
import type { ScheduledPost } from "@/types/scheduled-post";
import { reportCalendarError } from "@/lib/reportCalendarError";
import { apiErrorText } from "@/lib/apiErrorText";

interface Props {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  connectors: ConnectorResponse[];
  /** Seeds the account filter (e.g. the calendar's current account scope). */
  defaultConnectionId?: string | null;
  /** Called with the chosen post id. The caller loads it into the schedule modal. */
  onSelect: (postId: string) => void;
}

// Posts shown in the picker. Mirrors the "Link a post" drawer groups.
const PICKER_STATUSES = ["scheduled", "draft"] as const;
const PER_STATUS_LIMIT = 50;
// From this many characters the search asks the server, over every post; below it filters the loaded ones.
const SERVER_SEARCH_MIN = 2;
/** The posts API's own limit on `q`. */
const SEARCH_MAX = 200;

// Schedule-picker group order: start from what you'd most likely schedule
// (drafts), then already-scheduled posts last.
const PICKER_GROUP_ORDER: GroupKey[] = ["drafts", "scheduled"];

/**
 * Task-free post picker for the calendar's "+ Schedule" flow. Browse existing
 * draft / scheduled posts (search + status groups) and pick one — the caller
 * then loads it into the schedule modal with the clicked slot pre-filled. It
 * just emits the selected post id.
 */
export function SelectPostModal({
  open,
  onOpenChange,
  connectors,
  defaultConnectionId = null,
  onSelect,
}: Props) {
  const intl = useIntl();
  const [posts, setPosts] = React.useState<Post[]>([]);
  const [scheduled, setScheduled] = React.useState<ScheduledPost[]>([]);
  const [selectingId, setSelectingId] = React.useState<string | null>(null);
  const [query, setQuery] = React.useState("");
  const [openGroups, setOpenGroups] = React.useState<Record<GroupKey, boolean>>(
    { scheduled: true, drafts: true },
  );
  const [selectedConnectionId, setSelectedConnectionId] = React.useState<
    string | null
  >(defaultConnectionId);

  const trimmed = query.trim();
  const wantedSearch = trimmed.length >= SERVER_SEARCH_MIN ? trimmed : "";
  const settledSearch = useDebouncedValue(wantedSearch);
  // No search waits for nothing: a modal closed and opened again at once never asks for its last one.
  const search = wantedSearch && settledSearch;

  const reqIdRef = React.useRef(0);
  // The list shows its spinner until the read for this opening, account filter
  // and search lands (a search still being typed too, so "No posts match" never
  // flashes early): derived, so the effect that reads sets no state up front.
  const [loadedKey, setLoadedKey] = React.useState<string | null>(null);
  const readKey = `${selectedConnectionId ?? "all"}|${search}`;
  const loading = open && (loadedKey !== readKey || search !== wantedSearch);
  // The last finished read failed: the list says so (with Try again) instead
  // of reading as empty. A later successful read clears it; an abort never sets it.
  const [loadFailed, setLoadFailed] = React.useState(false);

  // Re-seed the account filter whenever the modal (re)opens, during render
  // (React 19's adjust-on-change); a closed modal forgets what it loaded.
  const [seed, setSeed] = React.useState({ open, defaultConnectionId });
  if (seed.open !== open || seed.defaultConnectionId !== defaultConnectionId) {
    setSeed({ open, defaultConnectionId });
    if (open) {
      setSelectedConnectionId(defaultConnectionId);
      // The last opening's pick is done: its button is live again.
      setSelectingId(null);
    } else {
      setLoadedKey(null);
      setQuery("");
    }
  }

  // Load the two pickable statuses in parallel (backend filters by a single
  // status), then every delivery row of exactly those posts so each row shows
  // its status and when, as the posts list does — never a first page of all
  // the user's rows (oldest first: a long history left the future ones out).
  // Only a new opening, filter or search spins.
  const loadPosts = React.useCallback(() => {
    const reqId = ++reqIdRef.current;
    // null = "all accounts"; "none"/uuid pass straight through to the API.
    const connId = selectedConnectionId ?? undefined;
    // State is set only in the read's callbacks, never before it returns.
    return Promise.all(PICKER_STATUSES.map((s) => listPosts(s, PER_STATUS_LIMIT, undefined, connId, search || undefined)))
      .then(async (byStatus) => {
        const loaded = byStatus.flatMap((r) => r.posts);
        const rows = loaded.length > 0 ? await listRowsForPosts(loaded.map((p) => p.id)) : [];
        if (reqId !== reqIdRef.current) return;
        setPosts(loaded);
        setScheduled(rows);
        setLoadFailed(false);
      })
      .catch((e) => {
        reportCalendarError("load schedulable posts", e);
        if (reqId === reqIdRef.current && (e as { name?: string })?.name !== "AbortError") {
          setLoadFailed(true);
          toast.error(intl.formatMessage({ id: "calendar.select_post.load_failed", defaultMessage: "Couldn't load posts" }), {
            description: apiErrorText(e, intl),
          });
        }
      })
      .finally(() => {
        if (reqId === reqIdRef.current) setLoadedKey(readKey);
      });
  }, [selectedConnectionId, search, readKey, intl]);

  React.useEffect(() => {
    if (!open) return;
    void loadPosts();
  }, [open, loadPosts]);

  const scheduledByPost = React.useMemo(() => {
    const m = new Map<string, ScheduledPost[]>();
    for (const sp of scheduled) {
      const arr = m.get(sp.postId);
      if (arr) arr.push(sp);
      else m.set(sp.postId, [sp]);
    }
    return m;
  }, [scheduled]);

  const handleSelect = (postId: string) => {
    setSelectingId(postId);
    onSelect(postId);
    onOpenChange(false);
  };

  const filtered = React.useMemo(() => {
    const q = trimmed.toLowerCase();
    // The server's matches stand as they are: its search reads a thread's parts and the channels' own texts too.
    if (!q || wantedSearch) return posts;
    return posts.filter((p) => (p.content ?? "").toLowerCase().includes(q));
  }, [posts, trimmed, wantedSearch]);

  const groups = React.useMemo(() => {
    const map: Record<GroupKey, Post[]> = {
      scheduled: [],
      drafts: [],
    };
    for (const p of filtered) map[classifyPost(p)].push(p);
    return map;
  }, [filtered]);

  const isSearching = trimmed.length > 0;

  // Read-only rows with one labelled pick: the composer the pick opens is where a post is edited.
  const renderCard = (p: Post) => (
    <PostPickRow
      key={p.id}
      post={p}
      rows={scheduledByPost.get(p.id)}
      connectors={connectors}
      onUse={() => handleSelect(p.id)}
      using={selectingId === p.id}
    />
  );

  return (
    <ResponsiveModal open={open} onOpenChange={onOpenChange}>
      <ResponsiveModalContent
        className="sm:!max-w-[480px] sm:w-[480px] sm:!p-0 sm:!gap-0 sm:!overflow-hidden flex flex-col"
        classNameWrapper="flex flex-col h-full"
        classNameWrapperMobile="flex flex-col h-full px-0 pb-0"
      >
        <ResponsiveModalHeader className="px-5 pt-5 pb-3 !space-y-0.5 border-b border-border shrink-0">
          <ResponsiveModalTitle>
            {intl.formatMessage({ id: "calendar.select_post.title", defaultMessage: "Schedule an existing post" })}
          </ResponsiveModalTitle>
          <p className="text-xs text-foreground-tertiary">
            {intl.formatMessage({
              id: "calendar.select_post.description",
              defaultMessage: "Pick a draft or scheduled post to schedule.",
            })}
          </p>
          {connectors.length > 0 && (
            <div className="flex items-center pt-2">
              <AccountDropdown
                connectors={connectors}
                selectedConnectionId={selectedConnectionId}
                onSelect={setSelectedConnectionId}
                allowNoAccount
              />
            </div>
          )}
        </ResponsiveModalHeader>

        <div className="px-4 pt-3 pb-2 shrink-0 border-b border-border/60">
          <div className="relative">
            <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 size-3.5 text-foreground-tertiary pointer-events-none" />
            <input
              type="text"
              placeholder={intl.formatMessage({ id: "calendar.select_post.search_placeholder", defaultMessage: "Search posts…" })}
              value={query}
              maxLength={SEARCH_MAX}
              onChange={(e) => setQuery(e.target.value)}
              className="w-full pl-8 pr-8 py-2 text-sm rounded-md border border-border bg-card outline-none focus:ring-2 focus:ring-foreground/20"
            />
            {query && (
              <button
                type="button"
                onClick={() => setQuery("")}
                aria-label={intl.formatMessage({ id: "calendar.select_post.clear_search", defaultMessage: "Clear search" })}
                className="tap-target absolute right-2 top-1/2 -translate-y-1/2 inline-flex items-center justify-center size-5 text-foreground-tertiary hover:bg-background-secondary"
              >
                <X className="size-3" />
              </button>
            )}
          </div>
        </div>

        <div className="flex-1 min-h-0 overflow-y-auto px-4 py-3 bg-background-secondary/40">
          {loading ? (
            <div className="flex items-center justify-center py-16 text-foreground-tertiary">
              <Loader2 className="size-4 animate-spin" />
            </div>
          ) : loadFailed ? (
            <div className="py-16 text-center text-sm text-foreground-tertiary" data-testid="select-post-load-error">
              <AlertCircle className="size-6 mx-auto mb-2 opacity-50" />
              <p>{intl.formatMessage({ id: "calendar.select_post.load_failed", defaultMessage: "Couldn't load posts" })}</p>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="mt-3"
                onClick={() => {
                  // Spin again while the retry reads.
                  setLoadedKey(null);
                  void loadPosts();
                }}
              >
                {intl.formatMessage({ id: "calendar.select_post.retry", defaultMessage: "Try again" })}
              </Button>
            </div>
          ) : filtered.length === 0 ? (
            <div className="py-16 text-center text-sm text-foreground-tertiary">
              <FileText className="size-6 mx-auto mb-2 opacity-50" />
              {isSearching
                ? intl.formatMessage({ id: "calendar.select_post.no_results", defaultMessage: "No posts match your search" })
                : intl.formatMessage({ id: "calendar.select_post.empty", defaultMessage: "No drafts or scheduled posts yet" })}
            </div>
          ) : isSearching ? (
            <div className="space-y-2">{filtered.map(renderCard)}</div>
          ) : (
            <div className="space-y-3">
              {PICKER_GROUP_ORDER.map((g) => {
                const list = groups[g];
                if (list.length === 0) return null;
                const isOpen = openGroups[g];
                return (
                  <section key={g}>
                    <GroupHeader
                      label={groupLabel(g, intl)}
                      count={list.length}
                      open={isOpen}
                      onToggle={() =>
                        setOpenGroups((prev) => ({ ...prev, [g]: !prev[g] }))
                      }
                    />
                    {isOpen && (
                      <div className="space-y-2 mt-1">{list.map(renderCard)}</div>
                    )}
                  </section>
                );
              })}
            </div>
          )}
        </div>
      </ResponsiveModalContent>
    </ResponsiveModal>
  );
}
