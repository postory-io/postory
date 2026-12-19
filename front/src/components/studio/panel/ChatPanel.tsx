"use client";

import { useCallback, useMemo, useState } from "react";
import { useIntl } from "react-intl";

import { SidePanel, SidePanelButton } from "@/components/layout/side-panel/SidePanel";
import { useStudioProjects } from "@/hooks/useStudioProjects";

import { StudioRailProvider, useStudioRail } from "../StudioRailContext";
import { groupProjectsByDate, PanelList } from "./PanelList";
import { useChatPanelState } from "./useChatPanelState";

/**
 * The chat panel of the agent's routes (the start page, a session),
 * mounted once around all of them by `ProtectedLayoutClient` so a
 * first prompt never remounts it. The app's one side panel (`SidePanel`):
 * from md the page card's left column under the card's bar; collapsed by
 * default to one button over the page's top-left corner;
 * a mouse resting on it slides the whole panel out over the
 * page, a click pins it open and the page makes room. Below md the panel is a
 * Sheet opened by `StudioProjectsButton`.
 *
 * A non-owner (a read-only preview of a session) gets no panel and no
 * column: the page hides it through `setRailHidden`.
 */
export function ChatPanel({ children }: { children: React.ReactNode }) {
  const intl = useIntl();
  const [query, setQuery] = useState("");
  const [railHidden, setRailHidden] = useState(false);
  const projectsState = useStudioProjects(query);
  const panel = useChatPanelState();
  const { expanded, sheetOpen, setSheetOpen, closePeek, lock, unlock } = panel;
  const title = intl.formatMessage({ id: "studio.panel.title", defaultMessage: "Chats" });
  const toggleLabels = {
    expand: intl.formatMessage({ id: "studio.panel.expand", defaultMessage: "Expand chats" }),
    pin: intl.formatMessage({ id: "studio.panel.pin", defaultMessage: "Keep chats open" }),
    collapse: intl.formatMessage({ id: "studio.panel.collapse", defaultMessage: "Collapse chats" }),
  };
  const groups = useMemo(() => groupProjectsByDate(projectsState.projects, intl), [projectsState.projects, intl]);

  // Closing the peek (or the Sheet) clears its search — adjusted during render, React's pattern for state that follows other state.
  const listOpen = expanded || sheetOpen;
  const [wasListOpen, setWasListOpen] = useState(listOpen);
  if (listOpen !== wasListOpen) {
    setWasListOpen(listOpen);
    if (!listOpen) setQuery("");
  }

  const onLayerOpenChange = useCallback((open: boolean) => (open ? lock("layer") : unlock("layer")), [lock, unlock]);
  const onSearchHold = useCallback((held: boolean) => (held ? lock("soft") : unlock("soft")), [lock, unlock]);

  const listProps = { query, onQueryChange: setQuery, groups, ...projectsState };

  return (
    <StudioRailProvider value={{
      openProjects: () => setSheetOpen(true),
      refreshProjects: projectsState.refetch,
      railHidden,
      setRailHidden,
      getProjectTitle: (id) => projectsState.projects.find((project) => project.id === id)?.title,
    }}>
      <SidePanel
        state={panel}
        title={title}
        toggleLabels={toggleLabels}
        testId="chat-panel"
        hidden={railHidden}
        pageClassName="flex min-h-0 min-w-0 flex-1 flex-col"
        renderBody={(place) => place === "panel"
          // A row or New chat: the peek gives way to the page it opens; a pin stays.
          ? <PanelList {...listProps} onNavigate={closePeek} onSearchHold={onSearchHold} onLayerOpenChange={onLayerOpenChange} />
          : <PanelList {...listProps} onNavigate={() => setSheetOpen(false)} />}
      >
        {children}
      </SidePanel>
    </StudioRailProvider>
  );
}

/**
 * Opens the chats Sheet on phones, from the shell bar's start on the agent's
 * routes. `iconBelowSm`: its icon alone below sm (its name stays the label).
 */
export function StudioProjectsButton({ className, iconBelowSm }: { className?: string; iconBelowSm?: boolean }) {
  const intl = useIntl();
  const { openProjects } = useStudioRail();
  const label = intl.formatMessage({ id: "studio.panel.title", defaultMessage: "Chats" });
  return <SidePanelButton label={label} onClick={openProjects} className={className} iconBelowSm={iconBelowSm} />;
}
