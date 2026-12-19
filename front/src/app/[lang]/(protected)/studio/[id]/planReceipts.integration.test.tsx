/**
 * The Plan tab and the chat's receipts read the same calendar: a post dragged to
 * another slot in the Plan re-reads the session, so its receipt says where the
 * post stands now without a reload; and a receipt whose
 * delivery moved since opens the Plan at the week it stands in now, not the week
 * the receipt first gave.
 */
import { fireEvent } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { beforeEach, expect, it, vi } from "vitest";
import { screen, userEvent, waitFor } from "@/test/render";
import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { setRouteParams } from "@/test/setup";
import { weekStartOf } from "@/components/studio/workspace/planDates";
import { makeConnector } from "@/test/factories/connectors";
import { connectorHandlers } from "@/test/msw/handlers/account";
import { PostDetailPage } from "./page";
import { SESSION_ID, renderChatPage, wire, wireSession, wireTask, type WireMessage } from "./chatTestKit";
import type { ActionCard } from "@/types/session";
import { receiptPlanTarget } from "./useStudioWorkPanel";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

beforeEach(() => setRouteParams({ id: SESSION_ID }));

const DAY = 24 * 60 * 60 * 1000;

function agentWithCards(content: string, cards: Record<string, unknown>[]): WireMessage {
  return wire.agent(content, { cards } as unknown as Partial<WireMessage>);
}

function receipt(connectionId: string, at: string, current: Record<string, unknown> = {}) {
  return {
    kind: "receipt", action: "queued", post_id: "d1", session_post_id: null,
    scheduled_post_ids: ["s1"], connection_ids: [connectionId], at, ...current,
  };
}

/** `GET …/plan`: the week asked for, with one queued delivery and a free slot of `c1` in it. */
function planHandler(connectionId: string) {
  const starts: string[] = [];
  return {
    starts,
    handler: http.get(api(`/api/sessions/${SESSION_ID}/plan`), ({ request }) => {
      const start = new URL(request.url).searchParams.get("start") ?? "";
      starts.push(start);
      const base = new Date(start).getTime();
      return HttpResponse.json({
        start, end: new Date(base + 7 * DAY).toISOString(),
        accounts: [{ id: connectionId, platform: "x", platform_username: "me", platform_display_name: null, platform_avatar_url: null }],
        items: [
          { id: "sched:s1", kind: "scheduled", connection_id: connectionId, at: new Date(base + DAY + 9 * 3600_000).toISOString(),
            post_id: "d1", scheduled_post_id: "s1", status: "pending", text: "Tea, brewed slowly.", from_this_chat: true },
          { id: "slot:1", kind: "slot", connection_id: connectionId, at: new Date(base + 2 * DAY + 10 * 3600_000).toISOString() },
        ],
        group_items: [],
      });
    }),
  };
}

it("re-reads the session after a Plan move, so the chat's receipt reads the new time", async () => {
  const x = makeConnector({ platform: "x", platform_username: "me" });
  // Next week's: a slot of this one may have gone by.
  const week = new Date(weekStartOf(new Date(Date.now() + 7 * DAY))).getTime();
  const queuedAt = new Date(week + DAY + 9 * 3600_000).toISOString();
  const movedAt = new Date(week + 2 * DAY + 10 * 3600_000).toISOString();
  const asked = wire.user("queue it");
  const before = wireSession({ messages: [asked, agentWithCards("Queued.", [receipt(x.id, queuedAt)])] });
  const after = wireSession({
    messages: [asked, agentWithCards("Queued.", [receipt(x.id, queuedAt, {
      current: "moved", current_at: movedAt, standing_ids: [], current_times: [{ connection_id: x.id, at: movedAt }],
    })])],
  });
  let moved = false;
  const plan = planHandler(x.id);
  server.use(
    http.get(api(`/api/sessions/${SESSION_ID}`), () => HttpResponse.json(moved ? after : before)),
    http.get(api(`/api/sessions/${SESSION_ID}/task`), () => HttpResponse.json(wireTask("none"))),
    http.put(api("/api/v1/scheduled-posts/plans/d1"), async ({ request }) => {
      expect(await request.json()).toMatchObject({ expect_whole_group: true, update: [{ scheduled_post_id: "s1" }] });
      moved = true;
      return HttpResponse.json({
        scheduled_posts: [{
          id: "s1", post_id: "d1", social_connection_id: x.id, scheduled_at: movedAt,
          status: "pending", created_at: "2026-11-15T08:00:00Z", updated_at: "2026-11-15T08:00:00Z",
        }],
        removed_ids: [],
      });
    }),
    plan.handler,
    ...connectorHandlers([x]),
  );
  renderChatPage(<PostDetailPage />);

  // The receipt opens the Plan on its day; the slot is on another one.
  await userEvent.setup().click(await screen.findByRole("button", { name: /^Queued .*Show in the work panel$/ }));
  await waitFor(() => {
    expect(document.querySelector('[data-plan-item="sched:s1"]')).not.toBeNull();
  }, { timeout: 8000 });
  expect(screen.queryByTestId("studio-plan-week")).toBeNull();
  await userEvent.setup().click(screen.getByRole("button", { name: "Week" }));
  await screen.findByTestId("studio-plan-week");
  const item = document.querySelector('[data-plan-item="sched:s1"]') as HTMLElement;
  // The free slot of the same week as the dragged item.
  const slot = screen.getAllByTestId("studio-plan-slot")
    .find((candidate) => item.compareDocumentPosition(candidate) & Node.DOCUMENT_POSITION_FOLLOWING) as HTMLElement;
  const dataTransfer = { effectAllowed: "", dropEffect: "", setData: () => {}, getData: () => "" };
  fireEvent.dragStart(item, { dataTransfer });
  fireEvent.dragOver(slot, { dataTransfer });
  fireEvent.drop(slot, { dataTransfer });

  // The open Plan sheet hides the chat from the accessibility tree: read the receipt by its label.
  expect(await screen.findByLabelText(/^Moved .*Show in the work panel$/, {}, { timeout: 8000 })).toBeInTheDocument();
  expect(screen.queryByLabelText(/^Queued .*Show in the work panel$/)).toBeNull();
}, 20000);

it("opens a moved receipt at the week its delivery stands in now", async () => {
  const x = makeConnector({ platform: "x", platform_username: "me" });
  const thisWeek = new Date(weekStartOf(new Date())).getTime();
  const givenAt = new Date(thisWeek + DAY + 9 * 3600_000).toISOString();
  const nowAt = new Date(thisWeek + 15 * DAY + 10 * 3600_000).toISOString();
  const session = wireSession({
    messages: [wire.user("queue it"), agentWithCards("Queued.", [receipt(x.id, givenAt, {
      current: "moved", current_at: nowAt, standing_ids: [], current_times: [{ connection_id: x.id, at: nowAt }],
    })])],
  });
  const plan = planHandler(x.id);
  server.use(
    http.get(api(`/api/sessions/${SESSION_ID}`), () => HttpResponse.json(session)),
    http.get(api(`/api/sessions/${SESSION_ID}/task`), () => HttpResponse.json(wireTask("none"))),
    plan.handler,
    ...connectorHandlers([x]),
  );
  const user = userEvent.setup();
  renderChatPage(<PostDetailPage />);

  await user.click(await screen.findByRole("button", { name: /^Moved .*Show in the work panel$/ }));
  await waitFor(() => expect(plan.starts.at(-1)).toBe(weekStartOf(new Date(nowAt))));
}, 15000);

it("aims a receipt at its first still-queued delivery's time now, else where they moved, else its own time", () => {
  const card: ActionCard = {
    kind: "receipt", action: "queued", code: null, postId: "d1", sessionPostId: null,
    scheduledPostIds: ["s1", "s2"], connectionIds: ["c1", "c2"], at: "2026-11-24T09:30:00Z",
    nextAllowedAt: null, focus: null, rangeFrom: null, rangeTo: null, issues: [], prompt: null,
  };
  // s1 was cancelled; s2 (c2) still queued, re-timed since.
  expect(receiptPlanTarget({ ...card, currentTimes: [{ connectionId: "c2", at: "2026-12-08T10:00:00Z" }] }))
    .toEqual({ at: "2026-12-08T10:00:00Z", deliveryId: "s2" });
  expect(receiptPlanTarget({ ...card, current: "moved", currentAt: "2026-12-01T10:00:00Z" }))
    .toEqual({ at: "2026-12-01T10:00:00Z", deliveryId: "s1" });
  expect(receiptPlanTarget(card)).toEqual({ at: "2026-11-24T09:30:00Z", deliveryId: "s1" });
  expect(receiptPlanTarget({ ...card, scheduledPostIds: [] })).toBeNull();
});
