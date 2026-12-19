"use client";
import { createContext, useContext, type ReactNode } from "react";

const NO_LABELS: string[] = [];

/**
 * What the calendar page hands every view and post card without threading it
 * through each one: the toolbar's label filter (`?labels=` — the fetches read
 * it), the opener a card's Duplicate uses for the new draft, and the post a
 * focus link points at. Outside the
 * calendar page the defaults apply: no filter, no opener.
 */
export interface CalendarCardsContextValue {
  /** Label ids the posts are filtered by (any of them); empty = no filter. */
  labelIds: string[];
  setLabelIds: (ids: string[]) => void;
  /** Open a post in the composer by id (the page's gated opener). */
  openPostById?: (postId: string) => void;
  /** The post a `?focus=` link brought into view: its cards blink a moment. */
  focusedPostId?: string | null;
}

const CalendarCardsContext = createContext<CalendarCardsContextValue>({
  labelIds: NO_LABELS,
  setLabelIds: () => {},
});

export function CalendarCardsProvider({
  value,
  children,
}: {
  value: CalendarCardsContextValue;
  children: ReactNode;
}) {
  return <CalendarCardsContext.Provider value={value}>{children}</CalendarCardsContext.Provider>;
}

export function useCalendarCards(): CalendarCardsContextValue {
  return useContext(CalendarCardsContext);
}

/** The filter as one string, for effect deps and request keys. */
export function labelKeyOf(labelIds: string[]): string {
  return labelIds.join(",");
}

/** The filter as a request option: none when no label is chosen. */
export function labelsOpt(labelIds: string[]): string[] | undefined {
  return labelIds.length ? labelIds : undefined;
}

/** `?labels=a,b` → ids, de-duplicated, order kept. */
export function parseLabelParam(raw: string | null): string[] {
  if (!raw) return NO_LABELS;
  const ids = [...new Set(raw.split(",").map((s) => s.trim()).filter(Boolean))];
  return ids.length ? ids : NO_LABELS;
}
