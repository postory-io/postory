import { format } from "date-fns";
import type { IntlShape } from "react-intl";
import { formatClock } from "../timeFormat";
import type { MoveBlock } from "./dropTime";

/** Why a card cannot move, in the words its toast and its tooltip share. */
export function moveBlockText(block: MoveBlock, intl: IntlShape): string {
  if (block === "approved") {
    return intl.formatMessage({
      id: "calendar.move.approved_cant_move",
      defaultMessage: "Approved in an AI agent — open it to review the copy and pick a new time",
    });
  }
  if (block === "archived") {
    return intl.formatMessage({
      id: "calendar.move.archived_cant_move",
      defaultMessage: "Archived posts can't move — use Back to Draft first",
    });
  }
  if (block === "reminded") {
    return intl.formatMessage({
      id: "calendar.move.reminded_cant_move",
      defaultMessage: "The reminder already went out — open the post to pick a new time",
    });
  }
  return intl.formatMessage({ id: "calendar.move.posted_cant_move", defaultMessage: "Published posts can't move — Duplicate instead" });
}

/** A moved card's new time as the ghost and the toast say it: "Thu 2:30 PM" (de "Do. 14:30"). */
export function moveLabel(at: Date, intl: IntlShape): string {
  return `${intl.formatDate(at, { weekday: "short" })} ${formatClock(format(at, "HH:mm:ss"), intl.locale)}`;
}
