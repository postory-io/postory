"use client";

import { createContext, useContext, useState, useCallback, useMemo } from "react";

interface ProcessingSessionContextValue {
  processingSessionIds: Set<string>;
  addProcessingSession: (id: string) => void;
  removeProcessingSession: (id: string) => void;
  setProcessingSessions: (ids: string[]) => void;
}

const defaultValue: ProcessingSessionContextValue = {
  processingSessionIds: new Set(),
  addProcessingSession: () => {},
  removeProcessingSession: () => {},
  setProcessingSessions: () => {},
};

const ProcessingSessionContext = createContext<ProcessingSessionContextValue>(defaultValue);

export function ProcessingSessionProvider({ children }: { children: React.ReactNode }) {
  const [ids, setIds] = useState<Set<string>>(() => new Set());

  const addProcessingSession = useCallback((id: string) => {
    setIds((prev) => {
      if (prev.has(id)) return prev;
      const next = new Set(prev);
      next.add(id);
      return next;
    });
  }, []);

  const removeProcessingSession = useCallback((id: string) => {
    setIds((prev) => {
      if (!prev.has(id)) return prev;
      const next = new Set(prev);
      next.delete(id);
      return next;
    });
  }, []);

  const setProcessingSessions = useCallback((newIds: string[]) => {
    setIds((prev) => {
      if (prev.size === newIds.length && newIds.every((id) => prev.has(id))) {
        return prev;
      }
      return new Set(newIds);
    });
  }, []);

  const value = useMemo<ProcessingSessionContextValue>(
    () => ({
      processingSessionIds: ids,
      addProcessingSession,
      removeProcessingSession,
      setProcessingSessions,
    }),
    [ids, addProcessingSession, removeProcessingSession, setProcessingSessions]
  );

  return (
    <ProcessingSessionContext.Provider value={value}>{children}</ProcessingSessionContext.Provider>
  );
}

export function useProcessingSession() {
  return useContext(ProcessingSessionContext);
}
