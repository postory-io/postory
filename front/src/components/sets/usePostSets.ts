"use client";
import { useCallback, useEffect, useSyncExternalStore } from "react";

import { reportCalendarError } from "@/lib/reportCalendarError";
import { deletePostSet, listPostSets, renamePostSet, savePostSet, type PostSet } from "@/services/postSets";

/**
 * The user's Sets, read once and shared by Settings → Sets and the composer ("Start from a set", "Save as set"):
 * a Set saved in the composer shows in the picker at once.
 */
let snapshot: PostSet[] | null = null;
let failed = false;
let inflight: Promise<void> | null = null;
const listeners = new Set<() => void>();

function emit() {
  for (const fn of listeners) fn();
}

function load(force = false): Promise<void> {
  if (inflight && !force) return inflight;
  inflight = listPostSets()
    .then((sets) => {
      snapshot = sets;
      failed = false;
      emit();
    })
    .catch((e: unknown) => {
      reportCalendarError("load post sets", e);
      failed = true;
      emit();
    })
    .finally(() => {
      inflight = null;
    });
  return inflight;
}

function subscribe(fn: () => void) {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

const getSnapshot = () => snapshot;
const getServerSnapshot = () => null;
const getFailed = () => failed;
const getServerFailed = () => false;
const EMPTY: PostSet[] = [];
const byName = (a: PostSet, b: PostSet) => a.name.localeCompare(b.name, undefined, { sensitivity: "base" });

/** For tests: forget the shared list. */
export function resetPostSetsCache() {
  snapshot = null;
  failed = false;
  inflight = null;
}

function put(set: PostSet) {
  if (!snapshot) return;
  snapshot = [...snapshot.filter((s) => s.id !== set.id && s.name.toLowerCase() !== set.name.toLowerCase()), set]
    .sort(byName);
  emit();
}

export function usePostSets(): {
  sets: PostSet[];
  loaded: boolean;
  failed: boolean;
  save: (postId: string, name: string, replace?: boolean) => Promise<PostSet>;
  rename: (id: string, name: string) => Promise<PostSet>;
  remove: (id: string) => Promise<void>;
  refresh: () => Promise<void>;
} {
  const list = useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);
  const loadFailed = useSyncExternalStore(subscribe, getFailed, getServerFailed);
  useEffect(() => {
    if (!snapshot) void load();
  }, []);
  const save = useCallback(async (postId: string, name: string, replace = false) => {
    const set = await savePostSet(postId, name, replace);
    put(set);
    return set;
  }, []);
  const rename = useCallback(async (id: string, name: string) => {
    const set = await renamePostSet(id, name);
    put(set);
    return set;
  }, []);
  const remove = useCallback(async (id: string) => {
    await deletePostSet(id);
    if (snapshot) {
      snapshot = snapshot.filter((s) => s.id !== id);
      emit();
    }
  }, []);
  const refresh = useCallback(() => load(true), []);
  return { sets: list ?? EMPTY, loaded: list !== null, failed: loadFailed, save, rename, remove, refresh };
}
