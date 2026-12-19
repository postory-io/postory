import type { IntlShape } from "react-intl";

function parse(iso: string | null | undefined): Date | null {
  if (!iso) return null;
  const at = new Date(iso);
  return Number.isNaN(at.getTime()) ? null : at;
}

/** `14:32` / `2:32 PM` — a clock time in the viewer's zone and language. */
export function clockTime(intl: IntlShape, iso: string): string {
  const at = parse(iso);
  return at ? intl.formatTime(at, { hour: "numeric", minute: "2-digit" }) : "";
}

/** `…` / `Nov 21` (the year only when it is not this one). */
export function shortDay(intl: IntlShape, iso: string, now: number = Date.now()): string {
  const at = parse(iso);
  if (!at) return "";
  const sameYear = at.getFullYear() === new Date(now).getFullYear();
  return intl.formatDate(at, { day: "numeric", month: "short", year: sameYear ? undefined : "numeric" });
}

/** «…» / "Updated Nov 21 at 2:32 PM" — exact, in the viewer's zone. */
export function refreshedAtLabel(intl: IntlShape, iso: string, now: number = Date.now()): string {
  return intl.formatMessage(
    { id: "connectors.refresh.updated_at", defaultMessage: "Updated {date} at {time}" },
    { date: shortDay(intl, iso, now), time: clockTime(intl, iso) },
  );
}

/** «…» — the channel card's line. */
export function cardRefreshedLabel(intl: IntlShape, iso: string, now: number = Date.now()): string {
  return intl.formatMessage(
    { id: "connectors.refresh.card_updated", defaultMessage: "Data refreshed {date}, {time}" },
    { date: shortDay(intl, iso, now), time: clockTime(intl, iso) },
  );
}
