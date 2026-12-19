/**
 *
 * The timeline is the only screen that merges two independently-paginated
 * endpoints into one array of local-day rows, so it is where a timezone or
 * fan-out mistake shows up as "my post vanished" rather than as an error.
 *
 * TIMEZONE NOTE: vitest runs `pool: "threads"` and V8 latches the zone at worker
 * start, so `process.env.TZ` cannot be moved from inside a test. The UTC+3 suite
 * below therefore really runs under
 *   TZ=Europe/Kyiv npx vitest run <this file>
 * and reports as SKIPPED anywhere
 * else — honest, instead of asserting Kyiv results under a UTC clock.
 */
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { getTimelineRange } from "@/services/calendarTimeline";

import { backendPost, backendScheduledPost } from "@/test/factories/backend";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { zonedDateKey } from "@/test/support/time";

// These are multi-request integration cases and the whole FE suite runs its
// files in parallel; the 5 s default trips on a loaded machine long before any
// of them is genuinely slow. Raised per FILE (not in vitest.config.mts, which is
// shared) so a real hang still fails rather than hanging the run.
vi.setConfig({ testTimeout: 30_000 });

const KYIV = "Europe/Kyiv";
/**
 * Gate on the OFFSET, not the zone name. `support/time`'s `describeInTz` compares
 * `Intl…resolvedOptions().timeZone` verbatim, and Node canonicalises
 * "Europe/Kyiv" to "Europe/Kiev" on older ICU — so a name check silently skips
 * even under `TZ=Europe/Kyiv`, which is the failure mode this whole file exists
 * to catch. July in Kyiv is UTC+3.
 */
const RUNNING_AT_UTC_PLUS_3 = new Date("2026-07-15T12:00:00Z").getHours() === 15;
const describeInKyiv = RUNNING_AT_UTC_PLUS_3 ? describe : describe.skip;
/** 2026-06-30 22:30 UTC = 2026-07-01 01:30 in Kyiv — the day BEFORE the window in UTC. */
const DRAFT_AT = "2026-06-30T22:30:00Z";
/** 2026-07-31 21:30 UTC = 2026-08-01 00:30 in Kyiv — the day AFTER the window in UTC. */
const SCHEDULED_AT = "2026-07-31T21:30:00Z";

function emptyPage() {
  return HttpResponse.json({ posts: [], next_cursor: null, has_more: false });
}

/**
 * The two endpoints `getTimelineRange` fans out to. Drafts use one status
 * pass over `GET /api/posts` when enabled.
 */
function timelineHandlers({
  scheduled = [] as ReturnType<typeof backendScheduledPost>[],
  drafts = [] as ReturnType<typeof backendPost>[],
} = {}) {
  return [
    http.get(api("/api/v1/scheduled-posts"), () =>
      HttpResponse.json({ scheduled_posts: scheduled, total: scheduled.length }),
    ),
    http.get(api("/api/posts"), ({ request }) => {
      const status = new URL(request.url).searchParams.get("status");
      if (status === "draft") {
        return HttpResponse.json({ posts: drafts, next_cursor: null, has_more: false });
      }
      return emptyPage();
    }),
  ];
}

describe("Timeline fan-out shape", () => {
  it("issues the four documented requests and returns their union", async () => {
    server.use(
      ...timelineHandlers({
        scheduled: [backendScheduledPost({ id: "sp-1", scheduled_at: "2026-07-15T09:00:00Z" })],
        drafts: [backendPost({ id: "d-1", status: "draft" })],
      }),
    );
    const requests = captureRequests();

    const items = await getTimelineRange("2026-07-01", "2026-07-31", "all", {
      includeDrafts: true,
    });

    const all = await requests.all();
    expect(all).toHaveLength(4);
    expect(await requests.count("/api/v1/scheduled-posts")).toBe(1);
    // Drafts, and the Failed page's failed Publish now deliveries.
    expect(await requests.count("/api/posts")).toBe(2);
    // The window's "Publish now" deliveries: they have no scheduled row.
    expect(await requests.count("/api/v1/calendar/history/publications")).toBe(1);

    const [scheduledReq] = await requests.matching("/api/v1/scheduled-posts");
    // Without limit=500 the backend default of 100 silently truncates a Month
    // view across several accounts, leaving holes on the timeline.
    expect(scheduledReq.searchParams.limit).toBe("500");

    const postReqs = await requests.matching("/api/posts");
    expect(postReqs.map((r) => `${r.searchParams.status}/${r.searchParams.delivery ?? ""}`).sort())
      .toEqual(["draft/", "scheduled/failed"]);

    expect(items.map((i) => i.id)).toEqual([
      "sp-1",
      "draft:d-1",
    ]);
  });

  it("skips the draft pass entirely when the 'Show drafts' toggle is off", async () => {
    server.use(...timelineHandlers());
    const requests = captureRequests();

    await getTimelineRange("2026-07-01", "2026-07-31", "all");

    // Only the failed Publish now read: no draft pass.
    const postReqs = await requests.matching("/api/posts");
    expect(postReqs.map((r) => r.searchParams.status)).toEqual(["scheduled"]);
  });
});

/**
 * I13's core contract, in whatever zone the runner happens to be in.
 *
 * The Kyiv suite below is the one that proves the SPECIFIC UTC+3 numbers, but it
 * is gated and therefore silent in the default `docker compose exec front npm run
 * test` run. This one is not: it derives the expected row from the ambient zone
 * with `Intl`, so it exercises `splitLocal` on every run and goes red if card
 * placement is ever switched to UTC (the exact regression Bug 2's neighbourhood
 * invites) or to some other zone.
 */
describe("Cards land on the viewer's own calendar day", () => {
  const AMBIENT = Intl.DateTimeFormat().resolvedOptions().timeZone;

  it("uses the browser's zone for the row, not UTC", async () => {
    server.use(
      ...timelineHandlers({
        scheduled: [backendScheduledPost({ id: "sp-late", scheduled_at: SCHEDULED_AT })],
        drafts: [backendPost({ id: "p-early", status: "draft", event_date: DRAFT_AT })],
      }),
    );

    const items = await getTimelineRange("2026-07-01", "2026-07-31", "all", {
      includeDrafts: true,
    });

    const byId = Object.fromEntries(
      items.map((i) => [i.id, i] as const),
    );
    expect(byId["draft:p-early"].date).toBe(zonedDateKey(DRAFT_AT, AMBIENT));
    expect(byId["sp-late"].date).toBe(zonedDateKey(SCHEDULED_AT, AMBIENT));
    // And the two instants really do straddle a day boundary somewhere, so this
    // is never a pair of trivially-equal strings.
    expect(zonedDateKey(DRAFT_AT, AMBIENT)).not.toBe(zonedDateKey(SCHEDULED_AT, AMBIENT));
    expect(zonedDateKey(DRAFT_AT, "Pacific/Auckland")).toBe("2026-07-01");
  });
});

describeInKyiv("A UTC+3 window (needs TZ=Europe/Kyiv)", () => {
  const handlers = () =>
    timelineHandlers({
      scheduled: [backendScheduledPost({ id: "sp-late", scheduled_at: SCHEDULED_AT })],
      drafts: [backendPost({ id: "p-early", status: "draft", event_date: DRAFT_AT })],
    });

  it("places every card on the local day the user sees, not the UTC one", async () => {
    server.use(...handlers());

    const items = await getTimelineRange("2026-07-01", "2026-07-31", "all", {
      includeDrafts: true,
    });

    const byId = Object.fromEntries(
      items.map((i) => [i.id, i] as const),
    );
    expect(byId["draft:p-early"].date).toBe(zonedDateKey(DRAFT_AT, KYIV)); // 2026-07-01
    expect(byId["draft:p-early"].date).toBe("2026-07-01");
    expect(byId["sp-late"].date).toBe(zonedDateKey(SCHEDULED_AT, KYIV)); // 2026-08-01
    expect(byId["sp-late"].date).toBe("2026-08-01");
  });

  /**
   * The window boundaries go out as instants: the server compares them with
   * `timestamptz` columns, so naive local wall-clock (`2026-07-01T00:00:00`)
   * would be read as UTC and shift a UTC+3 user's window by three hours.
   */
  it("asks the server for the user's local day boundaries, as instants", async () => {
    server.use(...handlers());
    const requests = captureRequests();

    await getTimelineRange("2026-07-01", "2026-07-31", "all");

    const [scheduledReq] = await requests.matching("/api/v1/scheduled-posts");
    // The WIRE STRING must already be unambiguous. Re-parsing it here would
    // convert it back through the local zone and prove nothing — the whole bug
    // is that the server does not share that zone.
    const localMidnightAsInstant = new Date("2026-07-01T00:00:00").toISOString();
    expect(localMidnightAsInstant).toBe("2026-06-30T21:00:00.000Z"); // sanity: we really are at UTC+3
    expect(scheduledReq.searchParams.date_from).toBe(localMidnightAsInstant);
  });
});
