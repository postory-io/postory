"use client";

import type { ReactNode } from "react";

import { CalendarCardsProvider } from "@/components/calendar/calendarCardsContext";
import type { CalendarPageState } from "../useCalendarPageState";
import { DraftsPageView } from "./DraftsPageView";
import { useDraftsController } from "./useDraftsController";

interface PostsListModeProps {
  state: CalendarPageState;
  modeToggle: ReactNode;
}

/**
 * The Calendar page's list mode (`/calendar?view=list`): Drafts · Scheduled ·
 * Published · Failed and the Archive. The account filter, the status and the
 * accounts are the page's (`useCalendarPageState`), so a pick in either mode holds in both.
 */
export function PostsListMode({ state, modeToggle }: PostsListModeProps) {
  const controller = useDraftsController({
    connectors: state.connectors,
    filterConnectionId: state.filterConnectionId,
    onSelectConnection: state.handleSelectConnector,
    labelIds: state.labelIds,
    setLabelIds: state.setLabelIds,
    statusFilter: state.statusFilter,
    rememberStatusFilter: state.rememberStatusFilter,
  });
  return (
    <CalendarCardsProvider value={state}>
      <DraftsPageView
        controller={controller}
        modeToggle={modeToggle}
      />
    </CalendarCardsProvider>
  );
}
