"use client";

import { createContext, useContext, useState, useCallback, type ReactNode } from "react";

interface HistoryContextValue {
  isOpen: boolean;
  openHistory: () => void;
  /** Shows History without taking the page: non-modal, focus stays where it is. */
  peekHistory: () => void;
  /** History is open by peekHistory: no overlay, no focus trap. */
  peeking: boolean;
  closeHistory: () => void;
  hasArchivedPosts: boolean;
  setHasArchivedPosts: (value: boolean) => void;
}

const HistoryContext = createContext<HistoryContextValue | null>(null);

export function HistoryProvider({ children }: { children: ReactNode }) {
  const [isOpen, setIsOpen] = useState(false);
  const [peeking, setPeeking] = useState(false);
  const [hasArchivedPosts, setHasArchivedPosts] = useState(false);

  const openHistory = useCallback(() => { setPeeking(false); setIsOpen(true); }, []);
  const peekHistory = useCallback(() => { setPeeking(true); setIsOpen(true); }, []);
  const closeHistory = useCallback(() => setIsOpen(false), []);

  return (
    <HistoryContext.Provider
      value={{
        isOpen,
        openHistory,
        peekHistory,
        peeking,
        closeHistory,
        hasArchivedPosts,
        setHasArchivedPosts,
      }}
    >
      {children}
    </HistoryContext.Provider>
  );
}

/** The History controls, or null outside a HistoryProvider (a hook rendered alone in a test). */
export function useHistoryOptional(): HistoryContextValue | null {
  return useContext(HistoryContext);
}

export function useHistory() {
  const context = useContext(HistoryContext);
  if (!context) {
    throw new Error("useHistory must be used within a HistoryProvider");
  }
  return context;
}
