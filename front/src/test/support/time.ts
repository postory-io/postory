/**
 * Clock + wire-format helpers.
 *
 * Two separate jobs that always travel together:
 *  1. `backendIso` / `backendIsoMicro` — emit the shapes FastAPI actually puts
 *     on the wire, so a fixture never accidentally proves the FE handles a
 *     format the backend never sends.
 *  2. `freezeAt` / `withTZ` — a deterministic clock and a non-UTC timezone,
 *     because every calendar/scheduling bug in this app is a timezone bug and a
 *     UTC-only test run hides all of them.
 */
import { describe, vi } from "vitest";

/**
 * The one canonical instant for the whole FE suite. Wednesday, mid-morning UTC:
 * exercises weekday logic without sitting on a boundary, and is far from any DST
 * transition. Mirrors §0.5's backend `NOW` so cross-stack fixtures line up.
 */
export const AT = "2026-07-15T10:30:00Z";
export const AT_DATE = new Date(AT);
/** Alias — the backend spec calls it NOW, §29 calls it AT. Same instant. */
export const NOW = AT_DATE;

/**
 * The timezone this process actually runs in.
 *
 * MEASURED, not assumed. vitest's `pool: "threads"` runs tests in worker
 * threads, and V8 latches the zone at thread start — assigning
 * `process.env.TZ` inside a test changes the variable and NOTHING else. A
 * "timezone sweep" written that way silently runs five times in UTC and proves
 * nothing, which is why `withTZ` below refuses rather than pretends.
 *
 * To run the suite in another zone, set it on the PROCESS:
 *   TZ=America/New_York npx vitest run <path>
 */
export const SUITE_TZ = Intl.DateTimeFormat().resolvedOptions().timeZone;

/** The zone we'd like CI to use by default — non-UTC hides no offset bugs. */
export const DEFAULT_TZ = "Europe/Kyiv";

/** True only when assigning `process.env.TZ` really moves `Date`. */
export const TZ_IS_MUTABLE = (() => {
  const before = process.env.TZ;
  const probe = SUITE_TZ === "UTC" ? "America/New_York" : "UTC";
  process.env.TZ = probe;
  const moved = Intl.DateTimeFormat().resolvedOptions().timeZone === probe;
  if (before === undefined) delete process.env.TZ;
  else process.env.TZ = before;
  return moved;
})();

/**
 * `describe` for a suite that MUST run in a specific zone. Skips (by name) when
 * the process is in a different one, so the run is honest about what it checked
 * instead of asserting UTC results under a New York heading.
 */
export function describeInTz(tz: string): typeof describe | typeof describe.skip {
  // Through ICU, as SUITE_TZ is: it still names Kyiv "Europe/Kiev", so a bare compare skipped
  // the Kyiv suites under TZ=Europe/Kyiv too.
  const canonical = Intl.DateTimeFormat(undefined, { timeZone: tz }).resolvedOptions().timeZone;
  return SUITE_TZ === canonical ? describe : describe.skip;
}

/**
 * `YYYY-MM-DD` for an instant in an EXPLICIT zone, independent of the process
 * timezone. This is what a timezone assertion should use: it works in every
 * runner and states the zone at the assertion site.
 */
export function zonedDateKey(value: Date | string | number, tz: string): string {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: tz,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(toDate(value));
}

/** `{ year, month, day, hour, minute }` for an instant in an explicit zone. */
export function zonedParts(value: Date | string | number, tz: string) {
  const parts = new Intl.DateTimeFormat("en-GB", {
    timeZone: tz,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).formatToParts(toDate(value));
  const get = (type: string) => Number(parts.find((p) => p.type === type)?.value ?? 0);
  return {
    year: get("year"),
    month: get("month"),
    day: get("day"),
    hour: get("hour") % 24,
    minute: get("minute"),
  };
}

function toDate(value: Date | string | number): Date {
  return value instanceof Date ? value : new Date(value);
}

/**
 * The backend's default datetime shape: `2026-07-22T10:00:00Z` — second
 * precision, no milliseconds. `Date#toISOString()` emits `.000Z`, which is NOT
 * what FastAPI sends; using it in a fixture masks parser bugs.
 */
export function backendIso(value: Date | string | number = AT_DATE): string {
  return toDate(value).toISOString().replace(/\.\d{3}Z$/, "Z");
}

/**
 * The 6-digit-microsecond variant FastAPI emits when the stored datetime has
 * sub-second precision: `2026-07-22T10:00:00.123456Z`. Real rows produced by
 * `datetime.now(timezone.utc)` look like this, so any parser the FE runs over a
 * timestamp must survive both forms.
 */
export function backendIsoMicro(
  value: Date | string | number = AT_DATE,
  micros = 123456,
): string {
  const base = backendIso(value).replace(/Z$/, "");
  return `${base}.${String(micros).padStart(6, "0")}Z`;
}

/** `YYYY-MM-DD` in the *local* zone — the calendar's date key format. */
export function localDateKey(value: Date | string | number = AT_DATE): string {
  const d = toDate(value);
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

export interface FreezeHandle {
  /** Restore the real timers and the original TZ. */
  restore: () => void;
}

/**
 * Freeze the clock (and optionally the timezone) for the current test.
 *
 * `shouldAdvanceTime: false` — nothing moves unless the test says so, which is
 * the only way to assert on a debounce/poll interval. Pair with `advance(ms)`.
 *
 * Call `restore()` in `afterEach` (or use the returned handle) — leaking fake
 * timers into the next test makes MSW requests hang forever.
 *
 * `tz` is honoured only when the process is already in that zone (see
 * `SUITE_TZ`); otherwise it throws for the same reason `withTZ` does.
 */
export function freezeAt(at: Date | string | number = AT, tz?: string): FreezeHandle {
  const previousTz = process.env.TZ;
  if (tz && tz !== SUITE_TZ && !TZ_IS_MUTABLE) {
    throw new Error(
      `freezeAt(..., "${tz}") cannot work: this process runs in ${SUITE_TZ} and the ` +
        "timezone is fixed at worker start. Run the file with TZ set, or drop the tz argument.",
    );
  }
  if (tz) setTz(tz);
  vi.useFakeTimers({ shouldAdvanceTime: false });
  vi.setSystemTime(toDate(at));
  return {
    restore() {
      vi.useRealTimers();
      if (tz) setTz(previousTz);
    },
  };
}

/** §25 spells it `freezeClock`. Same thing. */
export const freezeClock = freezeAt;

/**
 * Advance fake timers and flush the microtask queue, so promises chained off a
 * timer have actually run when this resolves. `apiRequest` retries an idempotent
 * GET after 700 ms — `await advance(700)` is the whole retry test.
 */
export async function advance(ms: number): Promise<void> {
  await vi.advanceTimersByTimeAsync(ms);
}

function setTz(tz: string | undefined): void {
  if (tz === undefined) delete process.env.TZ;
  else process.env.TZ = tz;
  new Date().getTimezoneOffset();
}

/**
 * Run `fn` with the process timezone set to `tz`.
 *
 * REFUSES rather than lying: under vitest's threads pool the zone cannot be
 * changed after the worker starts, so a silent no-op would produce a UTC result
 * under a "New York" heading. Either run the whole file in that zone
 * (`TZ=America/New_York npm run test -- <path>`, and gate with `describeInTz`)
 * or assert with the zone-explicit `zonedDateKey` / `zonedParts`.
 */
export function withTZ<T>(tz: string, fn: () => T): T;
export function withTZ<T>(tz: string, fn: () => Promise<T>): Promise<T>;
export function withTZ<T>(tz: string, fn: () => T | Promise<T>): T | Promise<T> {
  if (SUITE_TZ !== tz && !TZ_IS_MUTABLE) {
    throw new Error(
      `withTZ("${tz}") cannot work: this process runs in ${SUITE_TZ} and the timezone ` +
        "is fixed at worker start (vitest pool: \"threads\").\n" +
        `  - run the file in that zone:  TZ=${tz} npx vitest run <path>\n` +
        `    and wrap the suite in describeInTz("${tz}") so other runs skip it, or\n` +
        "  - assert with zonedDateKey(instant, tz) / zonedParts(instant, tz), which name the zone explicitly.",
    );
  }
  const previous = process.env.TZ;
  setTz(tz);
  let result: T | Promise<T>;
  try {
    result = fn();
  } catch (err) {
    setTz(previous);
    throw err;
  }
  if (result instanceof Promise) {
    return result.finally(() => setTz(previous));
  }
  setTz(previous);
  return result;
}

/** §25 spells it `withTz(tz, fn)` and also pins the clock. */
export function withTz<T>(tz: string, fn: () => T | Promise<T>, at: Date | string = AT) {
  return withTZ(tz, () => {
    const handle = freezeAt(at);
    const done = () => handle.restore();
    try {
      const result = fn();
      if (result instanceof Promise) return result.finally(done) as never;
      done();
      return result as never;
    } catch (err) {
      done();
      throw err;
    }
  });
}

/** §27 spells it `withSystemTime(at, fn)` — freeze only, no TZ change. */
export function withSystemTime<T>(at: Date | string, fn: () => T | Promise<T>) {
  const handle = freezeAt(at);
  const done = () => handle.restore();
  try {
    const result = fn();
    if (result instanceof Promise) return result.finally(done) as never;
    done();
    return result as never;
  } catch (err) {
    done();
    throw err;
  }
}
