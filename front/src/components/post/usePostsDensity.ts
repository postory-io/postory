"use client";
import { useCallback, useEffect, useState } from "react";

import { STORAGE_KEYS } from "@/lib/storageKeys";
import { safeLocalStorage } from "@/lib/safeStorage";

/** The posts list's density: the big cards, or one line per post (Cards by default). */
export type PostsDensity = "cards" | "compact";

const LS_KEY = STORAGE_KEYS.postsDensity;

function isValid(v: string | null): v is PostsDensity {
  return v === "cards" || v === "compact";
}

/**
 * The posts list's Cards | Compact choice, one for every tab; the list is
 * always grouped by date either way. Backed by localStorage and SSR-safe:
 * starts at "cards", hydrates on mount (no render-time read).
 */
export function usePostsDensity(): [PostsDensity, (v: PostsDensity) => void] {
  const [density, setDensity] = useState<PostsDensity>("cards");

  useEffect(() => {
    try {
      const saved = safeLocalStorage.getItem(LS_KEY);
      // The stored choice is read after mount (a render-time read is a hydration mismatch).
      // eslint-disable-next-line react-hooks/set-state-in-effect
      if (isValid(saved)) setDensity(saved);
    } catch {
      // ignore privacy-mode / quota errors
    }
  }, []);

  const setAndPersist = useCallback((v: PostsDensity) => {
    setDensity(v);
    try {
      safeLocalStorage.setItem(LS_KEY, v);
    } catch {
      // ignore
    }
  }, []);

  return [density, setAndPersist];
}
