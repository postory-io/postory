"use client";

import { createContext, useContext } from "react";

interface StudioRailContextValue {
  openProjects: () => void;
  refreshProjects: () => void;
  /** A non-owner viewing a session: the panel and its phone button are gone. */
  railHidden: boolean;
  setRailHidden: (hidden: boolean) => void;
  getProjectTitle: (id: string) => string | undefined;
}

const StudioRailContext = createContext<StudioRailContextValue>({
  openProjects: () => {},
  refreshProjects: () => {},
  railHidden: false,
  setRailHidden: () => {},
  getProjectTitle: () => undefined,
});

export const StudioRailProvider = StudioRailContext.Provider;

export function useStudioRail() {
  return useContext(StudioRailContext);
}
