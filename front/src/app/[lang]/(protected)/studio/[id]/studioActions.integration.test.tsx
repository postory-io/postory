/**
 * The Studio page's calendar actions: a turn that ends on a calendar view
 * opens the work panel's Plan tab at that week — the panel, never a feed card — and
 * a receipt's Cancel calls the REST cancel directly (no chat turn), a delivery
 * already gone reading as "no longer scheduled" rather than an error. Publish now
 * asks first: the card's placing button sends a button turn naming its post, and
 * only the confirmation card's Publish now sends the `publish_now` turn with that
 * card's offer id.
 */
import { http, HttpResponse } from "msw";
import { toast } from "sonner";
import { beforeEach, expect, it, vi } from "vitest";
import { screen, userEvent, waitFor } from "@/test/render";
import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { setRouteParams } from "@/test/setup";
import { weekStartOf } from "@/components/studio/workspace/planDates";
import { makeConnector } from "@/test/factories/connectors";
import { connectorHandlers } from "@/test/msw/handlers/account";
import { PostDetailPage } from "./page";
import {
  SESSION_ID, renderChatPage, sendResolver, sessionHandlers, wire, wirePost, wireSession, wireTask, type WireMessage,
} from "./chatTestKit";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

beforeEach(() => {
  setRouteParams({ id: SESSION_ID });
  vi.mocked(toast).mockClear();
  vi.mocked(toast.error).mockClear();
});

// The backend sends a view's range as local midnights of the chat's zone (`view_range`):
// built in the runner's TZ, the label reads Nov 23 – Nov 29 in any TZ.
const RANGE_FROM = new Date(2026, 10, 23).toISOString();
const RANGE_TO = new Date(2026, 10, 30).toISOString();

/** An agent reply carrying the session payload's `cards` (snake_case, as FastAPI sends). */
function agentWithCards(content: string, cards: Record<string, unknown>[]): WireMessage {
  return wire.agent(content, { cards } as unknown as Partial<WireMessage>);
}

/** `GET …/plan`: records each week asked for. */
function planHandler() {
  const starts: string[] = [];
  return {
    starts,
    handler: http.get(api(`/api/sessions/${SESSION_ID}/plan`), ({ request }) => {
      const start = new URL(request.url).searchParams.get("start") ?? "";
      starts.push(start);
      const accounts = [{ id: "c1", platform: "x", platform_username: "me", platform_display_name: null, platform_avatar_url: null }];
      return HttpResponse.json({ start, end: start, accounts, items: [] });
    }),
  };
}

it.each([
  ["Week", "a week", RANGE_TO, /^Plan · Nov 23 – Nov 29$/],
  ["Day", "one day", new Date(2026, 10, 24).toISOString(), /^Plan · .*Nov 23$/],
])("opens the Plan tab in %s at the range asked when the turn ends on a calendar view of %s", async (view, _, rangeTo, label) => {
  const asked = wire.user("show my calendar next week");
  const running = wireSession({ messages: [asked] });
  const done = wireSession({
    messages: [asked, agentWithCards("Your plan for Nov 23 – Nov 29 is open on the right.", [
      { kind: "plan", focus: "calendar", range_from: RANGE_FROM, range_to: rangeTo },
    ])],
  });
  const plan = planHandler();
  server.use(
    // A turn already running on load (the load reads the session twice), then done.
    ...sessionHandlers({ session: [running, running, done], task: [wireTask("processing", { task_id: "t9" }), wireTask("processing"), wireTask("completed")] }).handlers,
    plan.handler,
  );
  renderChatPage(<PostDetailPage />);

  // The board is empty, so the Plan tab is the one shown; until the turn ends nothing opens it.
  await waitFor(() => expect(screen.getByText(label)).toBeInTheDocument(), { timeout: 8000 });
  await waitFor(() => expect(plan.starts).toEqual([weekStartOf(new Date(RANGE_FROM))]));
  expect(await screen.findByRole("button", { name: view, pressed: true })).toBeInTheDocument();
  // This once: what the user last picked stays theirs.
  expect(Object.keys(localStorage).filter((key) => /plan/i.test(key))).toEqual([]);
}, 15000);

it("cancels a receipt's deliveries over REST, and reads a delivery already gone as no longer scheduled", async () => {
  const receipt = (scheduled: string) => ({
    kind: "receipt", action: "scheduled", post_id: "d1", session_post_id: null,
    scheduled_post_ids: [scheduled], connection_ids: [], at: "2026-11-24T09:30:00Z",
  });
  const session = wireSession({
    messages: [wire.user("schedule both"), agentWithCards("Scheduled.", [receipt("s1"), receipt("s2")])],
  });
  const cancels: { id: string; body: unknown }[] = [];
  server.use(
    ...sessionHandlers({ session }).handlers,
    planHandler().handler,
    http.patch(api("/api/v1/scheduled-posts/:id"), async ({ params, request }) => {
      cancels.push({ id: String(params.id), body: await request.json() });
      if (params.id === "s2") return HttpResponse.json({ detail: "Not found" }, { status: 404 });
      return HttpResponse.json({
        id: "s1", post_id: "d1", social_connection_id: "c1", scheduled_at: "2026-11-24T09:30:00Z",
        status: "cancelled", created_at: "2026-11-15T08:00:00Z", updated_at: "2026-11-15T08:00:00Z",
      });
    }),
  );
  const user = userEvent.setup();
  renderChatPage(<PostDetailPage />);

  const [first] = await screen.findAllByRole("button", { name: "Cancel" });
  await user.click(first);
  await waitFor(() => expect(toast).toHaveBeenCalledWith("Cancelled. The post is back in your drafts."));
  expect(cancels[0]).toEqual({ id: "s1", body: { status: "cancelled", return_to_draft: true } });
  await waitFor(() => expect(screen.getAllByRole("button", { name: "Cancel" })).toHaveLength(1));

  await user.click(screen.getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith("It's no longer scheduled."));
  expect(toast.error).not.toHaveBeenCalled();
  await waitFor(() => expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull());
}, 15000);

/** `POST …/messages` that records each body and accepts it. */
function sendRecorder(session: ReturnType<typeof wireSession>) {
  const bodies: Record<string, unknown>[] = [];
  return {
    bodies,
    handler: sendResolver(async ({ request }) => {
      bodies.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json({ task_id: null, session });
    }),
  };
}

it("publishes only by the confirmation card's button, which sends its offer id", async () => {
  const x = makeConnector({ platform: "x", platform_username: "me" });
  const offer = {
    kind: "publish_offer", offer_id: "o1", post_id: "d1", session_post_id: null, connection_ids: [x.id],
    preview: "Tea, brewed slowly.", credits: 1, expires_at: new Date(Date.now() + 5 * 60_000).toISOString(),
  };
  const session = wireSession({ messages: [wire.user("publish it now"), agentWithCards("Ready to publish on X.", [offer])] });
  const sends = sendRecorder(session);
  server.use(...sessionHandlers({ session }).handlers, planHandler().handler, ...connectorHandlers([x]), sends.handler);
  const user = userEvent.setup();
  renderChatPage(<PostDetailPage />);

  expect(await screen.findByText("Tea, brewed slowly.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Publish now" }));
  await waitFor(() => expect(sends.bodies).toHaveLength(1));
  expect(sends.bodies[0]).toMatchObject({ message: "Publish now", intent: "publish_now", offer_id: "o1" });
}, 15000);

it("keeps the newest reply's offer cards live when hidden thoughts precede them", async () => {
  const bsky = makeConnector({ platform: "bluesky", platform_username: "me.bsky.social" });
  const replyOffer = {
    kind: "reply_offer", offer_id: "r1", connection_id: bsky.id, platform: "bluesky", account: "Bluesky @me.bsky.social",
    max_chars: 300, credits_per_reply: 3, credits: 3, expires_at: new Date(Date.now() + 5 * 60_000).toISOString(),
    replies: [{ reply_to: "c1", author: "ann", comment: "Love it", parent_id: "p1", parent_preview: "Tea", draft: "Thanks!", answered: false, issue: null }],
  };
  const publishOffer = {
    kind: "publish_offer", offer_id: "o1", post_id: "d1", session_post_id: null, connection_ids: [bsky.id],
    preview: "Tea, brewed slowly.", credits: 1, expires_at: new Date(Date.now() + 5 * 60_000).toISOString(),
  };
  const session = wireSession({
    messages: [
      wire.user("answer my comments"), wire.thought("planning"), wire.thought("still planning"),
      agentWithCards("Here are replies, and the post is ready.", [replyOffer, publishOffer]),
    ],
  });
  const sends = sendRecorder(session);
  server.use(...sessionHandlers({ session }).handlers, planHandler().handler, ...connectorHandlers([bsky]), sends.handler);
  const user = userEvent.setup();
  renderChatPage(<PostDetailPage />);

  expect(await screen.findByTestId("reply-offer-card")).toBeInTheDocument();
  expect(screen.queryByTestId("reply-offer-closed")).toBeNull();
  expect(screen.getByRole("button", { name: "Publish now" })).toBeEnabled();
  await user.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() => expect(sends.bodies).toHaveLength(1));
  expect(sends.bodies[0]).toMatchObject({
    message: "Send 1 reply", intent: "reply_send", offer_id: "r1", replies: [{ reply_to: "c1", text: "Thanks!" }],
  });
}, 15000);

it("sends the post card's Publish now… as a button turn naming that post, never a publish", async () => {
  const x = makeConnector({ platform: "x", platform_username: "me" });
  // On an account: a card on none has nowhere to publish (its Queue says "Pick a channel").
  const board = wireSession({ posts: [wirePost("p1", { social_connection_id: x.id })] });
  const sends = sendRecorder(board);
  server.use(...sessionHandlers({ session: board }).handlers, planHandler().handler, ...connectorHandlers([x]), sends.handler);
  const user = userEvent.setup();
  renderChatPage(<PostDetailPage />);

  await user.click((await screen.findAllByRole("button", { name: "More ways to place this post" }))[0]);
  await user.click(await screen.findByRole("menuitem", { name: "Publish now…" }));
  await waitFor(() => expect(sends.bodies).toHaveLength(1));
  // The bubble reads "Publish now", not the menu's "Publish now…".
  expect(sends.bodies[0]).toMatchObject({ message: "Publish now", intent: "offer_publish", post_ids: ["p1"] });
  expect(sends.bodies[0].offer_id).toBeUndefined();
}, 15000);


it("lists what holds the card's Queue in the composer's issues badge, each row a way to its fix", async () => {
  const th = makeConnector({ platform: "threads", platform_username: "me_th" });
  const long = "word ".repeat(120).trim(); // 599: past Threads' 500
  const board = wireSession({ posts: [wirePost("p1", { social_connection_id: th.id, post: long })] });
  server.use(...sessionHandlers({ session: board }).handlers, planHandler().handler, ...connectorHandlers([th]));
  const user = userEvent.setup();
  renderChatPage(<PostDetailPage />);

  const badge = await screen.findByTestId("placing-issues");
  expect(badge).toHaveTextContent("1 issue");
  expect(screen.getByTestId("queue-main")).toBeDisabled();
  await user.click(badge);
  const list = await screen.findByTestId("placing-issues-list");
  expect(list).toHaveTextContent("Fix these to send the post");
  const [row] = screen.getAllByTestId("placing-issue");
  expect(row).toHaveTextContent("Threads @me_th: Part 1 exceeds the 500 character limit");
  // The text it is about: the card's editor, opened and focused.
  await user.click(row);
  await waitFor(() => expect(screen.getByTestId("session-post-body")).toHaveFocus());
}, 15000);

it("shows the chat's archive (History) when the turn ends on an archive click, leaving the chat box its next click", async () => {
  const asked = wire.user("Archive post");
  const running = wireSession({ messages: [asked] });
  const done = {
    ...wireSession({
      messages: [asked, agentWithCards("Moved “Tea notes” to your Archive.", [
        { kind: "receipt", action: "archived", post_id: "d1", session_post_id: "a1", connection_ids: [],
          scheduled_post_ids: [], preview: "Tea notes", status: "archived" },
      ])],
    }),
    archived_posts: [{ ...wirePost("a1"), post: "Tea notes", archived_at: "2026-11-23T10:00:00Z" }],
  } as ReturnType<typeof wireSession>;
  server.use(
    ...sessionHandlers({ session: [running, running, done], task: [wireTask("processing", { task_id: "t9" }), wireTask("processing"), wireTask("completed")] }).handlers,
  );
  const user = userEvent.setup();
  renderChatPage(<PostDetailPage />);

  const sheet = await screen.findByRole("dialog", { name: /Post History/ }, { timeout: 8000 });
  expect(sheet).toHaveTextContent("Tea notes");
  // Opened by the turn, not the user: no focus trap, no overlay — one click on the chat box
  // lands there and what is typed after it stays (a modal sheet ate that click).
  expect(sheet.contains(document.activeElement)).toBe(false);
  const box = screen.getByPlaceholderText(/Ask to refine/i);
  await user.click(box);
  await user.keyboard("restore it");
  expect(box).toHaveFocus();
  expect(box).toHaveValue("restore it");
}, 15000);
