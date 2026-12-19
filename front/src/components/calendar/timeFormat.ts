/**
 * Wall-clock labels for the calendar, in the app locale (`intl.locale`):
 * en keeps the 12-hour "9:05 AM" / "9 AM", es and de get their 24-hour "9:05" / "09:00".
 */

/** A wall-clock Date for an "HH:MM[:SS]" string; null for missing or junk input. */
function clockDate(hms: string | null | undefined): Date | null {
  if (!hms) return null;
  const [hStr, mStr] = hms.split(":");
  const h = Number(hStr);
  const m = Number(mStr);
  if (Number.isNaN(h)) return null;
  return new Date(2000, 0, 1, h, Number.isNaN(m) ? 0 : m);
}

const clockFormat = (locale: string) =>
  new Intl.DateTimeFormat(locale, { hour: "numeric", minute: "2-digit" });

/** Format an "HH:MM[:SS]" wall-clock string, e.g. en "9:05 AM", de "9:05". */
export function formatClock(hms: string | null | undefined, locale: string): string {
  const d = clockDate(hms);
  return d ? clockFormat(locale).format(d) : "";
}

/** The wall clock of a Date in the app locale: en "8:56 PM", de "20:56". */
export function formatClockAt(at: Date, locale: string): string {
  return Number.isNaN(at.getTime()) ? "" : clockFormat(locale).format(at);
}

/** Label an integer hour (0-23): en "9 AM", de "09:00" (a bare "9" reads as nothing). */
export function formatHour(hour: number, locale: string): string {
  const d = new Date(2000, 0, 1, hour);
  const hour12 = new Intl.DateTimeFormat(locale, { hour: "numeric" }).resolvedOptions().hour12;
  return hour12
    ? new Intl.DateTimeFormat(locale, { hour: "numeric" }).format(d)
    : new Intl.DateTimeFormat(locale, { hour: "2-digit", minute: "2-digit" }).format(d);
}

/**
 * Split an "HH:MM[:SS]" wall-clock string into its time and meridiem parts,
 * e.g. en { time: "8:35", meridiem: "AM" }, de { time: "8:35", meridiem: "" }.
 * Useful for compact, stacked layouts.
 */
export function formatClockParts(
  hms: string | null | undefined,
  locale: string
): { time: string; meridiem: string } {
  const d = clockDate(hms);
  if (!d) return { time: "", meridiem: "" };
  const parts = clockFormat(locale).formatToParts(d);
  const meridiem = parts.find((p) => p.type === "dayPeriod")?.value ?? "";
  const time = parts
    .filter((p) => p.type !== "dayPeriod")
    .map((p) => p.value)
    .join("")
    .trim();
  return { time, meridiem };
}

/**
 * IANA ids renamed since a browser's ICU data was cut, shown by their current
 * name: Chrome and Safari still report Kyiv as "Europe/Kiev". Display only —
 * the id sent to the server stays the browser's own.
 */
const RENAMED_ZONES: Record<string, string> = {
  "Europe/Kiev": "Europe/Kyiv",
  "Europe/Uzhgorod": "Europe/Kyiv",
  "Europe/Zaporozhye": "Europe/Kyiv",
  "Asia/Calcutta": "Asia/Kolkata",
  "Asia/Saigon": "Asia/Ho_Chi_Minh",
  "Asia/Katmandu": "Asia/Kathmandu",
  "Asia/Rangoon": "Asia/Yangon",
  "Atlantic/Faeroe": "Atlantic/Faroe",
  "America/Godthab": "America/Nuuk",
  "Pacific/Enderbury": "Pacific/Kanton",
};

/** A time zone id as the user should read it ("Europe/Kiev" → "Europe/Kyiv"). */
export function displayTimeZone(zone: string): string {
  return RENAMED_ZONES[zone] ?? zone;
}

/** The browser's time zone, by its current name, for a label. */
export function browserTimeZoneLabel(): string {
  return displayTimeZone(Intl.DateTimeFormat().resolvedOptions().timeZone);
}

function zoneName(at: Date, locale: string, timeZone?: string): string | null {
  try {
    const part = new Intl.DateTimeFormat(locale, { timeZoneName: "short", timeZone })
      .formatToParts(at)
      .find((p) => p.type === "timeZoneName");
    return part?.value ?? null;
  } catch {
    return null;
  }
}

/**
 * The browser's time zone on a date, short ("CET", "EEST", "EST"), for the
 * period label: every time on the grid is in it. A zone with no common
 * abbreviation in en-US (most of Europe) takes en-GB's, then the offset
 * ("GMT+4"). `zone` is its IANA name by its current spelling, for a tooltip. Null when the runtime
 * cannot say.
 */
export function timeZoneAbbreviation(at: Date, timeZone?: string): { short: string; zone: string } | null {
  const zone = timeZone ?? Intl.DateTimeFormat().resolvedOptions().timeZone;
  const offsetOnly = /^(GMT|UTC)([+-]|$)/;
  let short: string | null = null;
  for (const locale of ["en-US", "en-GB"]) {
    const name = zoneName(at, locale, timeZone);
    if (!name) continue;
    short ??= name;
    if (!offsetOnly.test(name)) {
      short = name;
      break;
    }
  }
  return short ? { short, zone: displayTimeZone(zone) } : null;
}
