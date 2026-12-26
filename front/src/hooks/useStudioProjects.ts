"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  deleteStudioProject,
  listStudioProjects,
  renameStudioProject,
} from "@/services/studio";
import { useAuth } from "@/hooks/useAuth";
import { useChatShareChanges } from "@/hooks/useChatShare";
import { ApiError } from "@/services/api";
import type { StudioProjectKind, StudioProjectSummary } from "@/types/studio";

const CHAT_RENAMED_EVENT = "postory:chat-renamed";

interface ChatRename {
  sessionId: string;
  title: string;
}

/** Calls `onRename` for every chat renamed on this page: the open chat's header follows its row. */
export function useChatRenames(onRename: (rename: ChatRename) => void): void {
  const latest = useRef(onRename);
  useEffect(() => { latest.current = onRename; });
  useEffect(() => {
    const listen = (event: Event) => latest.current((event as CustomEvent<ChatRename>).detail);
    window.addEventListener(CHAT_RENAMED_EVENT, listen);
    return () => window.removeEventListener(CHAT_RENAMED_EVENT, listen);
  }, []);
}

export function useStudioProjects(query: string) {
  // The route needs a verified email: an unverified account has nothing to list,
  // and asking would only earn a 401 ("Email not verified") on every visit.
  const { user } = useAuth();
  const canList = user?.is_email_verified === true;
  const [projects, setProjects] = useState<StudioProjectSummary[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [isLoadingMore, setIsLoadingMore] = useState(false);
  // A flag, not text: the rail says it in the reader's language.
  const [error, setError] = useState(false);
  const [hasMore, setHasMore] = useState(false);
  const cursorRef = useRef<string | null>(null);
  const requestRef = useRef(0);

  const load = useCallback(async (append = false) => {
    const request = ++requestRef.current;
    if (!canList) {
      setProjects([]);
      cursorRef.current = null;
      setHasMore(false);
      setError(false);
      setIsLoading(false);
      setIsLoadingMore(false);
      return;
    }
    append ? setIsLoadingMore(true) : setIsLoading(true);
    setError(false);
    try {
      const page = await listStudioProjects({
        cursor: append ? cursorRef.current : null,
        query,
      });
      if (request !== requestRef.current) return;
      setProjects((current) => append ? [...current, ...page.projects] : page.projects);
      cursorRef.current = page.nextCursor;
      setHasMore(page.hasMore);
    } catch {
      if (request !== requestRef.current) return;
      setError(true);
    } finally {
      if (request === requestRef.current) {
        setIsLoading(false);
        setIsLoadingMore(false);
      }
    }
  }, [query, canList]);

  useEffect(() => {
    const timeout = window.setTimeout(() => void load(false), 250);
    return () => window.clearTimeout(timeout);
  }, [load]);

  useEffect(() => {
    if (!canList || isLoading || isLoadingMore) return;
    let disposed = false;
    let refreshing = false;
    const refresh = async () => {
      // A tab in the background asks nothing; it reads once as it comes back.
      if (refreshing || document.visibilityState === "hidden") return;
      refreshing = true;
      const request = requestRef.current;
      try {
        // Refresh every loaded page, preserving pagination and avoiding a loading
        // flash. A new search/load/delete invalidates an older response.
        const fresh: StudioProjectSummary[] = [];
        let next: string | null = null;
        let more = false;
        do {
          const page = await listStudioProjects({ cursor: next, query, limit: Math.min(100, Math.max(20, projects.length - fresh.length)) });
          fresh.push(...page.projects);
          next = page.nextCursor;
          more = page.hasMore;
        } while (next && more && fresh.length < projects.length);
        if (disposed || request !== requestRef.current) return;
        // Nothing changed: the same rows, so nothing that shows them re-renders.
        setProjects((current) => JSON.stringify(current) === JSON.stringify(fresh) ? current : fresh);
        cursorRef.current = next;
        setHasMore(more);
        setError(false);
      } catch {
        // A temporary restart retains the last known rows/activity. An empty list
        // still exposes Retry; a subsequent successful refresh clears the error.
        if (!disposed && request === requestRef.current && projects.length === 0) setError(true);
      } finally {
        refreshing = false;
      }
    };
    const timer = window.setInterval(() => void refresh(), 5000);
    const onVisibility = () => void refresh();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      disposed = true;
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [canList, isLoading, isLoadingMore, projects.length, query]);

  // Shared or made private on this page: the row says so at once, an older refresh never undoes it.
  useChatShareChanges(({ sessionId, link }) => {
    ++requestRef.current;
    setProjects((current) => current.map((project) =>
      project.id === sessionId ? { ...project, isPublic: link !== null } : project,
    ));
  });

  const remove = useCallback(async (kind: StudioProjectKind, id: string, signal?: AbortSignal) => {
    ++requestRef.current;
    try {
      await deleteStudioProject(kind, id, signal);
    } catch (error) {
      // Already gone (an earlier delete that answered too late, another tab): deleted.
      if (!(error instanceof ApiError && error.status === 404)) throw error;
    }
    ++requestRef.current;
    setProjects((current) => current.filter((project) => project.id !== id));
  }, []);

  const rename = useCallback(async (kind: StudioProjectKind, id: string, title: string, signal?: AbortSignal) => {
    ++requestRef.current;
    await renameStudioProject(kind, id, title, signal);
    ++requestRef.current;
    setProjects((current) => current.map((project) =>
      project.id === id ? { ...project, title } : project,
    ));
    window.dispatchEvent(new CustomEvent<ChatRename>(CHAT_RENAMED_EVENT, { detail: { sessionId: id, title } }));
  }, []);

  const refetch = useCallback(() => load(false), [load]);

  return {
    projects,
    isLoading,
    isLoadingMore,
    error,
    hasMore,
    loadMore: () => load(true),
    refetch,
    remove,
    rename,
  };
}
