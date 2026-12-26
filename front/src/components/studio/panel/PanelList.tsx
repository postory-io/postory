"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { isToday, isWithinInterval, subDays } from "date-fns";
import { Loader2, Plus, Search } from "lucide-react";
import { FormattedMessage, useIntl, type IntlShape } from "react-intl";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { useStudioProjects } from "@/hooks/useStudioProjects";
import { cn } from "@/lib/utils";
import type { StudioProjectSummary } from "@/types/studio";

import { START_PATH } from "../agentRoutes";
import type { ProjectGroup } from "../railConfig";
import { ProjectRow } from "../StudioProjectRow";

export function groupProjectsByDate(projects: StudioProjectSummary[], intl: IntlShape): ProjectGroup[] {
  const groups = new Map<string, StudioProjectSummary[]>();
  const now = new Date();
  for (const project of projects) {
    const date = new Date(project.updatedAt);
    const label = isToday(date)
      ? intl.formatMessage({ id: "studio.rail.group_today", defaultMessage: "Today" })
      : isWithinInterval(date, { start: subDays(now, 7), end: now })
        ? intl.formatMessage({ id: "studio.rail.group_last_week", defaultMessage: "Previous 7 days" })
        : intl.formatDate(date, { month: "long", year: "numeric" });
    groups.set(label, [...(groups.get(label) ?? []), project]);
  }
  return [...groups].map(([label, grouped]) => ({ label, projects: grouped }));
}

interface PanelListProps extends ReturnType<typeof useStudioProjects> {
  query: string;
  onQueryChange: (value: string) => void;
  groups: ProjectGroup[];
  onNavigate: () => void;
  /** The search holds a peek against the mouse leaving while focused or holding a query. */
  onSearchHold?: (held: boolean) => void;
  onLayerOpenChange?: (open: boolean) => void;
}

/** The full chat panel: New chat, search, the chats grouped by date, and Load more. The panel's peek and pin, and the phone Sheet. */
export function PanelList({
  query,
  onQueryChange,
  groups,
  onNavigate,
  onSearchHold,
  onLayerOpenChange,
  ...state
}: PanelListProps) {
  const intl = useIntl();
  const searchPlaceholder = intl.formatMessage({ id: "studio.panel.search", defaultMessage: "Search chats" });
  const [searchFocused, setSearchFocused] = useState(false);

  const held = searchFocused || query !== "";
  useEffect(() => {
    if (!held || !onSearchHold) return;
    onSearchHold(true);
    return () => onSearchHold(false);
  }, [held, onSearchHold]);

  return (
    <div className="flex min-h-0 flex-1 flex-col px-[9px] pb-2 pt-2">
      <Link
        href={START_PATH}
        onClick={onNavigate}
        data-testid="chat-panel-new"
        className={cn(
          "mb-2 flex h-9 shrink-0 pointer-coarse:h-11 items-center gap-2 rounded-[10px] px-2 text-sm font-medium text-foreground transition-colors",
          "hover:bg-foreground/[0.06] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
        )}
      >
        <Plus className="size-4 shrink-0" strokeWidth={1.75} aria-hidden />
        {intl.formatMessage({ id: "studio.rail.new_chat", defaultMessage: "New chat" })}
      </Link>
      <div className="relative">
        <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
        <Input
          value={query}
          onChange={(event) => onQueryChange(event.target.value)}
          onFocus={() => setSearchFocused(true)}
          onBlur={() => setSearchFocused(false)}
          onKeyDown={(event) => {
            // A pinned list clears its search; a peek's Escape closes it (useSidePanelState), which clears it too.
            if (event.key === "Escape" && query) onQueryChange("");
          }}
          placeholder={searchPlaceholder}
          aria-label={searchPlaceholder}
          enterKeyHint="search"
          className="h-9 rounded-[10px] pl-8 text-base pointer-coarse:h-11 md:text-sm"
        />
      </div>
      {/* -mx-1/px-1: `overflow-y-auto` also clips horizontally, and the rows sit
          flush with that edge — which sliced the sides off the focus ring on the
          active project, leaving only its top and bottom. */}
      <div className="mt-3 -mx-1 min-h-0 flex-1 overflow-y-auto overflow-x-hidden px-1">
        {state.isLoading ? (
          <div className="flex justify-center py-8"><Loader2 className="size-4 animate-spin text-muted-foreground" /></div>
        ) : state.error ? (
          <div className="px-2 py-6 text-center text-sm text-muted-foreground">
            <p><FormattedMessage id="studio.rail.load_error" defaultMessage="Chats couldn’t be loaded." /></p>
            <Button variant="link" size="sm" onClick={state.refetch}>
              <FormattedMessage id="studio.rail.try_again" defaultMessage="Try again" />
            </Button>
          </div>
        ) : groups.length === 0 ? (
          <p className="px-2 py-6 text-sm text-muted-foreground">
            {query
              ? intl.formatMessage({ id: "studio.rail.no_match", defaultMessage: "No chats match “{query}”." }, { query })
              : intl.formatMessage({ id: "studio.rail.empty_hint", defaultMessage: "Your chats with the agent will appear here." })}
          </p>
        ) : (
          <div className="space-y-4 pb-3">
            {groups.map((group) => (
              <div key={group.label}>
                <p className="mb-1 px-2 text-[11px] text-faint">
                  {group.label}
                </p>
                <div className="space-y-0.5">
                  {group.projects.map((project) => (
                    <ProjectRow
                      key={`${project.kind}-${project.id}`}
                      project={project}
                      state={state}
                      onNavigate={onNavigate}
                      onLayerOpenChange={onLayerOpenChange}
                    />
                  ))}
                </div>
              </div>
            ))}
          </div>
        )}
        {!state.isLoading && !state.error && state.hasMore && (
          <Button variant="ghost" size="sm" className="w-full" onClick={state.loadMore} disabled={state.isLoadingMore}>
            {state.isLoadingMore && <Loader2 className="size-3.5 animate-spin" />}<FormattedMessage id="studio.rail.load_more" defaultMessage="Load more" />
          </Button>
        )}
      </div>
    </div>
  );
}
