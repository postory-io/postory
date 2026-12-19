"use client";
import { useCallback, useEffect, useMemo, useSyncExternalStore } from "react";
import { createPostLabel, deletePostLabel, listPostLabels, updatePostLabel } from "@/services/postLabels";
import { ApiError } from "@/services/api";
import { reportCalendarError } from "@/lib/reportCalendarError";
import type { PostLabel, PostLabelList } from "@/types/postLabel";

/**
 * The user's labels, read once and shared by the toolbar filter and every
 * card's menu (one request for a calendar of cards, not one per menu). A label
 * made from a card joins the shared list, so the filter offers it at once.
 * A label renamed, recoloured or deleted here is also kept in `edits`, so
 * labels other reads carried (a card's, the composer's) show it at once
 * (`useLiveLabels`) until their own data is read again.
 */
let snapshot: PostLabelList | null = null;
/** Labels edited in this page: the label as it is now, or null once deleted. */
let edits: ReadonlyMap<string, PostLabel | null> = new Map();
/** The last read failed (and none succeeded since): consumers say so and offer a retry. */
let failed = false;
let inflight: Promise<void> | null = null;
const listeners = new Set<() => void>();

function emit() {
  for (const fn of listeners) fn();
}

function load(force = false): Promise<void> {
  if (inflight && !force) return inflight;
  inflight = listPostLabels()
    .then((list) => {
      snapshot = list;
      failed = false;
      emit();
    })
    .catch((e: unknown) => {
      reportCalendarError("load post labels", e);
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
const getEdits = () => edits;
const EMPTY: string[] = [];
const getServerSnapshot = () => null;
const getFailed = () => failed;
const getServerFailed = () => false;

/** For tests: forget the shared list. */
export function resetPostLabelsCache() {
  snapshot = null;
  failed = false;
  inflight = null;
  edits = new Map();
}

const byName = (a: PostLabel, b: PostLabel) => a.name.localeCompare(b.name, undefined, { sensitivity: "base" });

function remember(id: string, label: PostLabel | null) {
  const next = new Map(edits);
  next.set(id, label);
  edits = next;
}

/** `labels` with this page's edits applied: a renamed or recoloured label as it is now, a deleted one gone. */
export function applyLabelEdits(labels: PostLabel[], made: ReadonlyMap<string, PostLabel | null> = edits): PostLabel[] {
  if (made.size === 0 || !labels.some((l) => made.has(l.id))) return labels;
  return labels.flatMap((l) => {
    if (!made.has(l.id)) return [l];
    const now = made.get(l.id);
    return now ? [now] : [];
  });
}

/** The ids of labels deleted in this page. */
export function useDeletedLabelIds(): ReadonlySet<string> {
  const made = useSyncExternalStore(subscribe, getEdits, getEdits);
  return useMemo(() => new Set([...made].filter(([, l]) => l === null).map(([id]) => id)), [made]);
}

/** A read's labels as they are now (see `applyLabelEdits`); the same array when no edit touches them. */
export function useLiveLabels<T extends PostLabel[] | null | undefined>(labels: T): T {
  const made = useSyncExternalStore(subscribe, getEdits, getEdits);
  return useMemo(() => (labels ? applyLabelEdits(labels, made) : labels) as T, [labels, made]);
}

export function usePostLabels(): {
  labels: PostLabel[];
  loaded: boolean;
  /** The list could not be read; `refresh` tries again. */
  failed: boolean;
  /** The palette tokens a label may take (empty until loaded). */
  colors: string[];
  create: (name: string) => Promise<PostLabel>;
  update: (id: string, patch: { name?: string; color?: string }) => Promise<PostLabel>;
  remove: (id: string) => Promise<void>;
  refresh: () => Promise<void>;
} {
  const list = useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);
  const loadFailed = useSyncExternalStore(subscribe, getFailed, getServerFailed);
  useEffect(() => {
    if (!snapshot) void load();
  }, []);
  const create = useCallback(async (name: string) => {
    const label = await createPostLabel(name);
    if (snapshot) {
      const labels = [...snapshot.labels, label].sort(byName);
      snapshot = { ...snapshot, labels };
      emit();
    }
    return label;
  }, []);
  const update = useCallback(async (id: string, patch: { name?: string; color?: string }) => {
    const label = await updatePostLabel(id, patch);
    if (snapshot) {
      const labels = snapshot.labels.map((l) => (l.id === id ? label : l)).sort(byName);
      snapshot = { ...snapshot, labels };
    }
    remember(id, label);
    emit();
    return label;
  }, []);
  const remove = useCallback(async (id: string) => {
    try {
      await deletePostLabel(id);
    } catch (e) {
      // Gone already (deleted in another tab or by an agent): what the user wanted holds.
      if (!(e instanceof ApiError && e.status === 404)) throw e;
    }
    if (snapshot) snapshot = { ...snapshot, labels: snapshot.labels.filter((l) => l.id !== id) };
    remember(id, null);
    emit();
  }, []);
  const refresh = useCallback(() => load(true), []);
  return {
    labels: list?.labels ?? [],
    colors: list?.colors ?? EMPTY,
    loaded: !!list,
    failed: loadFailed && !list,
    create,
    update,
    remove,
    refresh,
  };
}
