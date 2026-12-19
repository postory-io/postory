"use client";
import { useEffect, useState } from "react";
import { STORAGE_KEYS } from "@/lib/storageKeys";
import { safeLocalStorage } from "@/lib/safeStorage";

export const CALENDAR_FILTER_LS_KEY = STORAGE_KEYS.calendarSelectedConnection;
const FILTER_EVENT = "postory:calendar-filter-changed";

export function setCalendarSelectedConnection(id: string | null): void {
  if (typeof window === "undefined") return;
  if (id) {
    safeLocalStorage.setItem(CALENDAR_FILTER_LS_KEY, id);
  } else {
    safeLocalStorage.removeItem(CALENDAR_FILTER_LS_KEY);
  }
  window.dispatchEvent(new CustomEvent(FILTER_EVENT, { detail: id }));
}

/** Read the calendar's selected connection id, kept in sync across components/tabs. */
export function useCalendarSelectedConnection(): string | null {
  const [id, setId] = useState<string | null>(() => {
    if (typeof window === "undefined") return null;
    return safeLocalStorage.getItem(CALENDAR_FILTER_LS_KEY);
  });

  useEffect(() => {
    const onStorage = (e: StorageEvent) => {
      if (e.key === CALENDAR_FILTER_LS_KEY) setId(e.newValue);
    };
    const onCustom = (e: Event) => {
      const ce = e as CustomEvent<string | null>;
      setId(ce.detail ?? null);
    };
    window.addEventListener("storage", onStorage);
    window.addEventListener(FILTER_EVENT, onCustom as EventListener);
    return () => {
      window.removeEventListener("storage", onStorage);
      window.removeEventListener(FILTER_EVENT, onCustom as EventListener);
    };
  }, []);

  return id;
}
