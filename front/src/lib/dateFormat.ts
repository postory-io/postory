import { format, parseISO } from "date-fns";

export type DateInput = Date | string | number;

export type DateStyle = "short" | "long" | "full" | "compact";
export type DateTimeStyle = "short" | "long";

function toDate(input: DateInput): Date {
  if (input instanceof Date) return input;
  if (typeof input === "number") return new Date(input);
  return parseISO(input);
}

const DATE_PATTERNS: Record<DateStyle, string> = {
  short: "MMM d, yyyy",
  long: "MMMM d, yyyy",
  full: "EEEE, MMMM d, yyyy",
  compact: "EEE, MMM d",
};

const TIME_PATTERN = "h:mm a";

const DATETIME_PATTERNS: Record<DateTimeStyle, string> = {
  short: "MMM d, yyyy, h:mm a",
  long: "MMMM d, yyyy 'at' h:mm a",
};

export function formatDate(input: DateInput, style: DateStyle = "short"): string {
  return format(toDate(input), DATE_PATTERNS[style]);
}

export function formatTime(input: DateInput): string {
  return format(toDate(input), TIME_PATTERN);
}

export function formatDateTime(
  input: DateInput,
  style: DateTimeStyle = "short"
): string {
  return format(toDate(input), DATETIME_PATTERNS[style]);
}

export function formatHour(hour: number): string {
  return format(new Date(2000, 0, 1, hour), "h a");
}

// SSR-safe date formatters that always render in UTC, so server and client
// produce identical output (avoids React #418 hydration mismatches when a
// post is published near a date boundary in UTC).
const PUBLISHED_DATE_FORMATTERS: Record<DateStyle, Intl.DateTimeFormat> = {
  short: new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    timeZone: "UTC",
  }),
  long: new Intl.DateTimeFormat("en-US", {
    month: "long",
    day: "numeric",
    year: "numeric",
    timeZone: "UTC",
  }),
  full: new Intl.DateTimeFormat("en-US", {
    weekday: "long",
    month: "long",
    day: "numeric",
    year: "numeric",
    timeZone: "UTC",
  }),
  compact: new Intl.DateTimeFormat("en-US", {
    weekday: "short",
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  }),
};

export function formatPublishedDate(
  input: DateInput,
  style: DateStyle = "short"
): string {
  const date = input instanceof Date ? input : new Date(input);
  return PUBLISHED_DATE_FORMATTERS[style].format(date);
}
