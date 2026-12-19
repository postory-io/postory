import type { CardFocus } from "@/types/session";

/** The window event a board card listens for to open on an account's tab. */
export const CARD_FOCUS_EVENT = "postory:card-focus";

/**
 * Ask board card `focus.postId` to open on `focus.accountId`'s tab, with its settings strip open
 * for `panel: "settings"` (`SessionPostCard` listens). The card must be on screen: bring it into
 * view first (`useStudioWorkPanel.showPost`).
 */
export function requestCardFocus(focus: CardFocus): void {
  window.dispatchEvent(new CustomEvent<CardFocus>(CARD_FOCUS_EVENT, { detail: focus }));
}

/** The window event a board card listens for to open its composer at a time (the Plan's free slot). */
export const CARD_SCHEDULE_EVENT = "postory:card-schedule";

export interface CardSchedule {
  postId: string;
  /** The time its channels open on, ISO. */
  at: string;
}

/** Ask board card `postId` to open its composer on that time. The card must be on screen, as for `requestCardFocus`. */
export function requestCardSchedule(schedule: CardSchedule): void {
  window.dispatchEvent(new CustomEvent<CardSchedule>(CARD_SCHEDULE_EVENT, { detail: schedule }));
}
