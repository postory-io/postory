"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

import {
  getAccountSlots,
  setAccountSlotsEnabled,
  updateAccountSlots,
  type PostingSlot,
  type PostingSlots,
} from "@/services/accountSlots";

/** Sorted by weekday then time, without duplicates — the order the API answers. */
export function normalizeSlots(slots: PostingSlot[]): PostingSlot[] {
  const seen = new Set<string>();
  return slots
    .filter((slot) => {
      const key = `${slot.weekday}-${slot.time}`;
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    })
    .sort((a, b) => a.weekday - b.weekday || a.time.localeCompare(b.time));
}

const sameSlots = (a: PostingSlot[], b: PostingSlot[]) =>
  a.length === b.length &&
  a.every((slot, i) => slot.weekday === b[i].weekday && slot.time === b[i].time);

/** The slot editor's state: the saved answer, the edited list, save and reset. */
export function useAccountSlots(connectionId: string) {
  const [saved, setSaved] = useState<PostingSlots | null>(null);
  const [draft, setDraft] = useState<PostingSlot[]>([]);
  const [loadFailed, setLoadFailed] = useState(false);
  const [busy, setBusy] = useState(false);

  const accept = useCallback((answer: PostingSlots) => {
    setSaved(answer);
    setDraft(normalizeSlots(answer.slots));
  }, []);

  useEffect(() => {
    let live = true;
    getAccountSlots(connectionId)
      .then((answer) => live && accept(answer))
      .catch((err) => {
        console.error("Failed to load posting slots:", err);
        if (live) setLoadFailed(true);
      });
    return () => {
      live = false;
    };
  }, [accept, connectionId]);

  const add = useCallback((weekdays: number[], time: string) => {
    setDraft((prev) =>
      normalizeSlots([...prev, ...weekdays.map((weekday) => ({ weekday, time }))]),
    );
  }, []);

  const remove = useCallback((slot: PostingSlot) => {
    setDraft((prev) =>
      prev.filter((s) => !(s.weekday === slot.weekday && s.time === slot.time)),
    );
  }, []);

  const write = useCallback(
    async (slots: PostingSlot[]) => {
      setBusy(true);
      try {
        accept(await updateAccountSlots(connectionId, slots));
      } finally {
        setBusy(false);
      }
    },
    [accept, connectionId],
  );

  /** Slots on or off: the saved list is kept, so on again restores it. */
  const setEnabled = useCallback(
    async (enabled: boolean) => {
      setBusy(true);
      try {
        accept(await setAccountSlotsEnabled(connectionId, enabled));
      } finally {
        setBusy(false);
      }
    },
    [accept, connectionId],
  );

  const dirty = useMemo(
    () => saved !== null && !sameSlots(draft, normalizeSlots(saved.slots)),
    [draft, saved],
  );

  return {
    saved,
    draft,
    dirty,
    busy,
    loadFailed,
    add,
    remove,
    save: () => write(draft),
    reset: () => write([]),
    setEnabled,
  };
}
