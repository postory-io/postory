/**
 * `calendarTimeline.ts` — the local-wall-clock projection and the three-way
 * fan-out behind the calendar timeline.
 *
 * TIMEZONE NOTE (read `src/test/README.md` §6 first): vitest's `pool: "threads"`
 * latches the zone at worker start, so a test cannot switch it. Every zone
 * assertion below therefore either
 *   (a) states the zone explicitly via `zonedParts(instant, tz)`, so it is true
 *       in whatever zone the runner happens to use, or
 *   (b) lives in a zone-gated block, which runs only under
 *       `TZ=Europe/Kyiv npx vitest run <path>`
 *       and is skipped (by name) otherwise.
 *
 * The Kyiv gate accepts the legacy `Europe/Kiev` spelling as well: the ICU build
 * in the `front` image canonicalises `TZ=Europe/Kyiv` to `Europe/Kiev`, so an
 * exact-name gate would skip a run that HAS the zone applied.
 */
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import {
  draftPostToTimelineItem,
  fetchDraftPosts,
  getTimelineRange,
  scheduledPostToTimelineItem,
} from "./calendarTimeline";

import { CONTENT_PREVIEW_CHARS } from "@/lib/calendarTimelineItems";
import { backendPost } from "@/test/factories/backend";
import { makePost } from "@/test/factories/posts";
import { makeScheduledPost } from "@/test/factories/scheduling";
import { api } from "@/test/msw/base";
import { captureRequests, type RecordedRequest } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { describeInTz, SUITE_TZ, zonedParts } from "@/test/support/time";

// The suite shares one container with the other FE suites, so a worker can be
// starved for seconds at a time. Nothing here touches a real network (MSW runs
// in-process), so a generous ceiling costs nothing and removes the only source
// of flakiness observed in this directory.
vi.setConfig({ testTimeout: 20_000 });

/** Runs only when the process really is in Kyiv time, under either spelling. */
const describeKyiv = ["Europe/Kyiv", "Europe/Kiev"].includes(SUITE_TZ) ? describe : describe.skip;
const LATE_JUNE = "2026-06-30T22:30:00Z"; // 2026-07-01 01:30 in Kyiv (UTC+3)

/**
 * Run `fn` with `Date` swapped for a double whose LOCAL accessors sit
 * `offsetMinutes` from UTC — i.e. a browser in a fixed-offset zone.
 *
 * This exists because the zone-gated blocks below DO NOT RUN in the default
 * container command (the image is UTC), and under UTC `getFullYear()` and
 * `getUTCFullYear()` agree — so every remaining case in this file passes against
 * a UTC-based `splitLocal`. Measured, not assumed: rewriting `splitLocal` to the
 * `getUTC*` accessors left this whole file green before these cases existed,
 * which means the P0 "anchor to the viewer's local day" contract was unguarded
 * in CI. Switching the process zone is not an option — vitest's `pool:
 * "threads"` latches it at worker start (probed: assigning `process.env.TZ`
 * inside a worker does not move `Date`).
 *
 * The double leaves the epoch value untouched and shifts only the local
 * accessors, which is exactly what a real non-UTC browser does.
 */
function withFakeZone<T>(offsetMinutes: number, fn: () => T): T {
  const Real = Date;
  const off = offsetMinutes * 60_000;

  class Zoned extends Date {
    constructor(...args: unknown[]) {
      if (args.length === 0) {
        super();
      } else if (args.length === 1) {
        const value = args[0];
        super(value instanceof Real ? value.getTime() : (value as string | number));
      } else {
        const [y, mo, d = 1, h = 0, mi = 0, s = 0, ms = 0] = args as number[];
        super(Real.UTC(y, mo, d, h, mi, s, ms) - off);
      }
    }

    /** This instant expressed so that its UTC accessors read as local time. */
    private asLocal(): Date {
      return new Real(this.getTime() + off);
    }

    getFullYear() {
      return this.asLocal().getUTCFullYear();
    }
    getMonth() {
      return this.asLocal().getUTCMonth();
    }
    getDate() {
      return this.asLocal().getUTCDate();
    }
    getDay() {
      return this.asLocal().getUTCDay();
    }
    getHours() {
      return this.asLocal().getUTCHours();
    }
    getMinutes() {
      return this.asLocal().getUTCMinutes();
    }
    getSeconds() {
      return this.asLocal().getUTCSeconds();
    }
    getMilliseconds() {
      return this.asLocal().getUTCMilliseconds();
    }
    getTimezoneOffset() {
      return -offsetMinutes;
    }
    setDate(day: number) {
      const local = this.asLocal();
      local.setUTCDate(day);
      return this.setTime(local.getTime() - off);
    }
  }

  globalThis.Date = Zoned as unknown as DateConstructor;
  const restore = () => {
    globalThis.Date = Real;
  };
  try {
    const result = fn();
    if (result instanceof Promise) return result.finally(restore) as T;
    restore();
    return result;
  } catch (err) {
    restore();
    throw err;
  }
}

/** The local Y-M-D / H:M the projection should produce, computed independently. */
function expectedLocal(iso: string, tz: string = SUITE_TZ) {
  const p = zonedParts(iso, tz);
  const pad = (n: number) => String(n).padStart(2, "0");
  return {
    date: `${p.year}-${pad(p.month)}-${pad(p.day)}`,
    hhmm: `${pad(p.hour)}:${pad(p.minute)}`,
  };
}

describe("splitLocal (via the timeline projections)", () => {
  it("anchors a scheduled post to the viewer's LOCAL day, not the UTC day", () => {
    const item = scheduledPostToTimelineItem(makeScheduledPost({ scheduledAt: LATE_JUNE }));
    const expected = expectedLocal(LATE_JUNE);

    expect(item.date).toBe(expected.date);
    expect(item.startTime?.slice(0, 5)).toBe(expected.hhmm);
  });

  it("anchors a draft to the local day of its event date", () => {
    const item = draftPostToTimelineItem(makePost({ eventDate: LATE_JUNE }));
    const expected = expectedLocal(LATE_JUNE);

    expect(item.date).toBe(expected.date);
  });

  it("zero-pads the wall clock so times sort as strings", () => {
    const item = scheduledPostToTimelineItem(
      makeScheduledPost({ scheduledAt: "2026-11-01T08:05:07Z" }),
    );

    expect(item.startTime).toMatch(/^\d{2}:\d{2}:\d{2}$/);
  });

  /**
   * These three run in EVERY runner, including the UTC container, because the
   * zone comes from the Date double rather than from the process. They are the
   * ones that actually fail when `splitLocal` reaches for the UTC accessors.
   */
  describe("with a non-UTC viewer zone (fixed-offset Date double)", () => {
    it("rolls a 22:30Z instant onto the NEXT local day for a UTC+3 viewer", () => {
      const item = withFakeZone(180, () =>
        scheduledPostToTimelineItem(makeScheduledPost({ scheduledAt: LATE_JUNE })),
      );

      expect(item.date).toBe("2026-07-01");
      expect(item.startTime).toBe("01:30:00");
    });

    it("keeps a 22:30Z instant on the PREVIOUS local day for a U viewer", () => {
      const item = withFakeZone(-420, () =>
        scheduledPostToTimelineItem(makeScheduledPost({ scheduledAt: "2026-07-01T22:30:00Z" })),
      );

      expect(item.date).toBe("2026-07-01");
      expect(item.startTime).toBe("15:30:00");
    });

    it("anchors a draft's event date to the local day too, not just scheduled posts", () => {
      const item = withFakeZone(180, () =>
        draftPostToTimelineItem(makePost({ id: "p1", eventDate: LATE_JUNE })),
      );

      expect(item.date).toBe("2026-07-01");
      expect(item.startTime).toBe("01:30:00");
    });
  });

  describeKyiv("in Europe/Kyiv (UTC+3)", () => {
    it("rolls 22:30Z onto the next local day at 01:30", () => {
      const item = scheduledPostToTimelineItem(makeScheduledPost({ scheduledAt: LATE_JUNE }));

      expect(item.date).toBe("2026-07-01");
      expect(item.startTime).toBe("01:30:00");
    });
  });

  describeInTz("America/Los_Angeles")("in America/Los_Angeles (UTC-7)", () => {
    it("keeps 22:30Z on the previous local day at 15:30", () => {
      const item = scheduledPostToTimelineItem(
        makeScheduledPost({ scheduledAt: "2026-07-01T22:30:00Z" }),
      );

      expect(item.date).toBe("2026-07-01");
      expect(item.startTime).toBe("15:30:00");
    });
  });
});

describe("draftPostToTimelineItem", () => {
  it("namespaces the id so a draft can never collide with a ScheduledPost row", () => {
    const post = makePost({ id: "p1", socialConnectionId: null, content: "x".repeat(200) });

    const item = draftPostToTimelineItem(post);

    expect(item.id).toBe("draft:p1");
    expect(item.postId).toBe("p1");
    expect(item.socialConnectionId).toBe("");
    expect(item.contentPreview).toHaveLength(Math.min(200, CONTENT_PREVIEW_CHARS));
  });
});

/* ------------------------------------------------------------------ *
 * getTimelineRange — the three-way fan-out
 * ------------------------------------------------------------------ */

interface TimelineWorld {
  requests: () => Promise<RecordedRequest[]>;
  postsFor: (status: string) => Promise<RecordedRequest[]>;
}

/**
 * Serve the two timeline endpoints. `pages` drives the posts cursor loop:
 * one entry per response, each `{ posts, has_more, next_cursor }`.
 */
function serveTimeline({
  scheduled = [] as unknown[],
  total,
  direct = [] as unknown[],
  postsByStatus = {} as Record<string, { posts: unknown[]; has_more: boolean; next_cursor: string | null }[]>,
}: {
  scheduled?: unknown[];
  /** The scheduled list's `total` (more than one page of `scheduled` repeats it). */
  total?: number;
  direct?: unknown[];
  postsByStatus?: Record<string, { posts: unknown[]; has_more: boolean; next_cursor: string | null }[]>;
}): TimelineWorld {
  const recorder = captureRequests();
  const cursorsSeen: Record<string, number> = {};
  server.use(
    // Pages by offset and limit, as the server does: each page its own rows.
    http.get(api("/api/v1/scheduled-posts"), ({ request }) => {
      const q = new URL(request.url).searchParams;
      const offset = Number(q.get("offset") ?? 0);
      const limit = Number(q.get("limit") ?? 500);
      return HttpResponse.json({ scheduled_posts: scheduled.slice(offset, offset + limit), total: total ?? scheduled.length });
    }),
    http.get(api("/api/v1/calendar/history/publications"), () =>
      HttpResponse.json({
        publications: direct.map((d) => ({ delivered_at: (d as { delivered_at: string }).delivered_at, direct: d })),
        next_cursor: null,
      }),
    ),
    http.get(api("/api/posts"), ({ request }) => {
      const status = new URL(request.url).searchParams.get("status") ?? "";
      const pages = postsByStatus[status] ?? [{ posts: [], has_more: false, next_cursor: null }];
      const i = cursorsSeen[status] ?? 0;
      cursorsSeen[status] = i + 1;
      return HttpResponse.json(pages[Math.min(i, pages.length - 1)]);
    }),
  );
  return {
    requests: () => recorder.all(),
    postsFor: async (status) =>
      (await recorder.matching("/api/posts")).filter((r) => r.searchParams.status === status),
  };
}

describe("getTimelineRange", () => {
  it("sends the window as the UTC instants of its local days", async () => {
    // A naive "2026-07-01T00:00:00" the backend would read as UTC: a UTC+3
    // viewer's first three hours would belong to the day before.
    const world = serveTimeline({});

    await getTimelineRange("2026-07-01", "2026-07-31", "all");

    const [req] = (await world.requests()).filter((r) => r.path === "/api/v1/scheduled-posts");
    expect(req.searchParams.date_from).toBe(new Date(2026, 6, 1, 0, 0, 0, 0).toISOString());
    expect(req.searchParams.date_to).toBe(new Date(2026, 6, 31, 23, 59, 59, 999).toISOString());
    expect(req.searchParams.date_from).toMatch(/Z$/);
  });

  const scheduledRow = (i: number) => ({
    id: `sp${i}`, post_id: "p1", social_connection_id: "c1", user_id: "u1",
    scheduled_at: "2026-07-10T09:00:00Z", status: "failed", mode: "auto", retry_count: 0,
    failure_code: null, published_at: null, platform_post_id: null, platform_post_url: null,
    next_retry_at: null, created_at: "2026-07-01T00:00:00Z", updated_at: "2026-07-01T00:00:00Z",
  });

  it("follows the scheduled list's total past one 500-row page: row 501 is there, once", async () => {
    const world = serveTimeline({ scheduled: Array.from({ length: 501 }, (_, i) => scheduledRow(i)) });

    const items = await getTimelineRange("2026-07-01", "2026-07-31", "all");

    const reqs = (await world.requests()).filter((r) => r.path === "/api/v1/scheduled-posts");
    expect(reqs.map((r) => r.searchParams.offset)).toEqual([undefined, "500"]);
    expect(items).toHaveLength(501);
    expect(new Set(items.map((it) => it.id)).size).toBe(501);
    expect(items.truncated).toBeUndefined();
  });

  it("says so when the window holds more rows than its pages read", async () => {
    // 20 pages of 500 read; the server says 10,001.
    serveTimeline({ scheduled: Array.from({ length: 10_001 }, (_, i) => scheduledRow(i)) });

    const items = await getTimelineRange("2026-07-01", "2026-07-31", "all");

    expect(items).toHaveLength(10_000);
    expect(items.truncated).toBe(true);
  });

  it("draws what went out on its real day, the plan kept for actions; what failed stays at its slot", async () => {
    const out = new Date(2026, 6, 10, 9, 5).toISOString();
    serveTimeline({ scheduled: [
      { ...scheduledRow(1), status: "published", scheduled_at: new Date(2026, 6, 14, 15).toISOString(), published_at: out },
      { ...scheduledRow(2), status: "failed", scheduled_at: new Date(2026, 6, 14, 15).toISOString() },
      { ...scheduledRow(3), status: "published", scheduled_at: new Date(2026, 6, 14, 15).toISOString(), published_at: null },
    ] });

    const [went, failed, unrecorded] = await getTimelineRange("2026-07-01", "2026-07-31", null);

    expect(went).toMatchObject({ date: "2026-07-10", startTime: "09:05:00", publishedAt: out });
    expect(new Date(went.scheduledAt)).toEqual(new Date(2026, 6, 14, 15));
    expect(failed).toMatchObject({ date: "2026-07-14", startTime: "15:00:00" });
    expect(unrecorded).toMatchObject({ date: "2026-07-14", startTime: "15:00:00" });
  });

  it("names who wrote the post, not who scheduled it, as one identity", async () => {
    serveTimeline({ scheduled: [
      { ...scheduledRow(1), created_via: "web", post_created_via: "chat" },
      { ...scheduledRow(2), created_via: "mcp", client_kind: "ai_app", client_label: "Claude", post_created_via: "web" },
      { ...scheduledRow(3), created_via: "mcp", client_kind: "ai_app", client_label: "Claude", post_created_via: null },
    ] });

    const [agent, own, legacy] = await getTimelineRange("2026-07-01", "2026-07-31", null);

    expect(agent.createdVia).toBe("chat");
    expect([own.createdVia, own.clientKind, own.clientLabel]).toEqual(["web", undefined, undefined]);
    expect(legacy).toMatchObject({ createdVia: "mcp", clientLabel: "Claude" });
  });

  it("draws the window's Publish now deliveries, which have no scheduled row", async () => {
    const world = serveTimeline({
      direct: [
        {
          id: "pt1", post_id: "p1", social_connection_id: "c1", social_connection_platform: "x",
          social_connection_username: "me", social_connection_avatar_url: null,
          delivered_at: "2026-07-10T09:00:00Z", content: "went out now", is_thread: false,
          published_part_count: 1, platform_post_url: null, has_platform_ids: true, platform_deleted: false,
          preview_media: null, created_via: "web", labels: [],
        },
      ],
    });

    const items = await getTimelineRange("2026-07-01", "2026-07-31", "c1");

    const [req] = (await world.requests()).filter((r) => r.path === "/api/v1/calendar/history/publications");
    expect(req.searchParams).toMatchObject({ kind: "direct", social_connection_id: "c1" });
    expect(req.searchParams.date_from).toBe(new Date(2026, 6, 1).toISOString());
    expect(items).toEqual([expect.objectContaining({ id: "direct:pt1", status: "published", delivery: "direct" })]);
  });

  it("draws a Publish now still going out as its post's one card, not beside its draft", async () => {
    const world = serveTimeline({
      direct: [
        {
          id: "pt1", post_id: "p1", social_connection_id: "c1", social_connection_platform: "threads",
          social_connection_username: "me", social_connection_avatar_url: null, publishing: true,
          delivered_at: "2026-07-10T09:00:00Z", content: "part one", is_thread: true,
          published_part_count: 1, next_part: { at: "2026-07-10T10:00:00Z", published: 1, parts: 2 },
          platform_post_url: null, has_platform_ids: true, platform_deleted: false,
          preview_media: null, created_via: "web", labels: [],
        },
      ],
      postsByStatus: {
        draft: [{
          posts: ["p1", "p2"].map((id) => backendPost({ id, status: "draft", event_date: LATE_JUNE })),
          has_more: false, next_cursor: null,
        }],
      },
    });

    const items = await getTimelineRange("2026-07-01", "2026-07-31", "all", { includeDrafts: true });

    const [req] = (await world.requests()).filter((r) => r.path === "/api/v1/calendar/history/publications");
    expect(req.searchParams.publishing).toBe("true");
    expect(items.map((i) => i.id)).toEqual(["direct:pt1", "draft:p2"]);
    expect(items[0].status).toBe("publishing");
  });

  it("asks for the full 500-row page — the backend default of 100 silently drops posts from wide windows", async () => {
    const world = serveTimeline({});

    await getTimelineRange("2026-07-01", "2026-07-31", "all");

    const [req] = (await world.requests()).filter((r) => r.path === "/api/v1/scheduled-posts");
    expect(req.searchParams.limit).toBe("500");
  });

  it.each([
    ["all", undefined],
    ["c1", "c1"],
    [null, undefined],
  ])("maps scope %s to connection_id %s", async (scope, expected) => {
    const world = serveTimeline({});

    await getTimelineRange("2026-07-01", "2026-07-31", scope as string | null);

    const [req] = (await world.requests()).filter((r) => r.path === "/api/v1/scheduled-posts");
    expect(req.searchParams.connection_id).toBe(expected);
  });

  it("does not fetch posts when drafts are hidden", async () => {
    const world = serveTimeline({});

    await getTimelineRange("2026-07-01", "2026-07-31", "all", { includeDrafts: false });

    expect(await world.postsFor("draft")).toHaveLength(0);
  });

  it("fetches the draft pass when drafts are shown", async () => {
    const world = serveTimeline({});

    await getTimelineRange("2026-07-01", "2026-07-31", "all", { includeDrafts: true });

    expect(await world.postsFor("draft")).toHaveLength(1);
  });

  it("reads the Archive's posts only when asked, as cards that read archived at their event date", async () => {
    const world = serveTimeline({
      postsByStatus: {
        archived: [{ posts: [backendPost({ id: "pa", status: "archived", event_date: LATE_JUNE })], has_more: false, next_cursor: null }],
      },
    });

    await getTimelineRange("2026-07-01", "2026-07-31", "all", { includeDrafts: true });
    expect(await world.postsFor("archived")).toHaveLength(0);

    const items = await getTimelineRange("2026-07-01", "2026-07-31", "all", { includeDrafts: true, includeArchived: true });
    const [req] = await world.postsFor("archived");
    expect(req.searchParams.date_from).toBeTruthy();
    expect(req.searchParams.date_to).toBeTruthy();
    const archived = items.find((i) => i.postId === "pa");
    expect(archived).toMatchObject({ id: "archived:pa", postStatus: "archived" });
  });

  it("merges scheduled posts and drafts into one array", async () => {
    const world = serveTimeline({
      scheduled: [
        {
          ...JSON.parse(
            JSON.stringify(
              // one real wire row is enough — the transform itself is covered elsewhere
              {
                id: "sp1",
                post_id: "p9",
                social_connection_id: "c1",
                user_id: "u1",
                scheduled_at: "2026-07-10T09:00:00Z",
                status: "pending",
                mode: "auto",
                retry_count: 0,
                failure_code: null,
                published_at: null,
                platform_post_id: null,
                platform_post_url: null,
                next_retry_at: null,
                cancel_requested_at: null,
                created_at: "2026-07-01T09:00:00Z",
                updated_at: "2026-07-01T09:00:00Z",
                post_content: "scheduled one",
                post_topic_tag: null,
                post_community_id: null,
                post_share_with_followers: true,
                post_media: [],
                social_connection_platform: "x",
                social_connection_username: "tester",
                social_connection_avatar_url: null,
              },
            ),
          ),
        },
      ],
      postsByStatus: {
        draft: [
          {
            posts: [backendPost({ id: "p1", status: "draft", event_date: LATE_JUNE })],
            has_more: false,
            next_cursor: null,
          },
        ],
      },
    });

    const items = await getTimelineRange("2026-07-01", "2026-07-31", "all", {
      includeDrafts: true,
    });

    expect(items.map((i) => i.type)).toEqual(["post", "post"]);
    expect(items.map((i) => (i as { id: string }).id)).toEqual(["sp1", "draft:p1"]);
    expect(await world.requests()).not.toHaveLength(0);
  });

  describeKyiv("in Europe/Kyiv (UTC+3)", () => {
    it("places a 2026-06-30T22:30Z draft on the 2026-07-01 row", () => {
      const item = draftPostToTimelineItem(makePost({ id: "p1", eventDate: LATE_JUNE }));

      expect(item.date).toBe("2026-07-01");
    });
  });
});

describe("listAllPosts cursor loop (via fetchDraftPosts)", () => {
  it("follows next_cursor to the end and returns every page's posts", async () => {
    const page = (n: number, hasMore: boolean) => ({
      posts: Array.from({ length: n }, (_, i) => backendPost({ id: `p${i}`, status: "draft" })),
      has_more: hasMore,
      next_cursor: hasMore ? `cursor-${n}` : null,
    });
    const world = serveTimeline({
      postsByStatus: { draft: [page(100, true), page(100, true), page(50, false)] },
    });

    const items = await fetchDraftPosts(undefined, "2026-07-01T00:00:00", "2026-07-31T23:59:59", true);

    expect(items).toHaveLength(250);
    const reqs = await world.postsFor("draft");
    expect(reqs).toHaveLength(3);
    expect(reqs[0].searchParams.cursor).toBeUndefined();
    expect(reqs[1].searchParams.cursor).toBe("cursor-100");
    expect(reqs[2].searchParams.cursor).toBe("cursor-100");
  });

  it("stops at 10 pages when the server never says has_more:false — no infinite loop", async () => {
    const world = serveTimeline({
      postsByStatus: {
        draft: [
          { posts: [backendPost({ status: "draft" })], has_more: true, next_cursor: "c" },
        ],
      },
    });

    const items = await fetchDraftPosts(undefined, "2026-07-01T00:00:00", "2026-07-31T23:59:59", true);

    expect(await world.postsFor("draft")).toHaveLength(10);
    expect(items).toHaveLength(10);
  });
});
