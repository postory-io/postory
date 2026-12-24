/**
 * A Studio card written for several accounts is placed one account at a time:
 * published on X, its Bluesky version tab read
 * "Published · X" too and offered no Queue — Bluesky could only be queued by
 * typing. The footer reads the shown tab's account (`placement.sent`, the
 * session GET's per-account read): Published on X's tab; on Bluesky's, the
 * card's own Queue, whose button turn names that account alone.
 */
import { http, HttpResponse } from "msw";
import { beforeEach, expect, it, vi } from "vitest";
import { screen, userEvent, waitFor, within } from "@/test/render";
import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { setRouteParams } from "@/test/setup";
import { makeConnector } from "@/test/factories/connectors";
import { connectorHandlers } from "@/test/msw/handlers/account";
import { scheduledPostHandlers } from "@/test/msw/handlers/scheduledPosts";
import { backendScheduledPost } from "@/test/factories/backend";
import { PostDetailPage } from "./page";
import { SESSION_ID, renderChatPage, sendResolver, sessionHandlers, wirePost, wireSession } from "./chatTestKit";

/** The card's Queue button, with or without its next free slot ("Queue · Mon 9:00"). */
const QUEUE = /^Queue( · .+)?$/;

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

beforeEach(() => setRouteParams({ id: SESSION_ID }));

const x = makeConnector({ platform: "x", platform_username: "me" });
const bsky = makeConnector({ platform: "bluesky", platform_username: "me.bsky.social" });

function board(placement: Record<string, unknown>) {
  return wireSession({
    social_connection_id: x.id,
    posts: [{
      ...wirePost("p1", {
        post: "Tea, brewed slowly.", social_connection_id: x.id, per_connection_settings: { [bsky.id]: { target: true } },
      }),
      saved_draft_id: "d1",
      placement,
    } as unknown as ReturnType<typeof wirePost>],
  });
}

function render(session: ReturnType<typeof wireSession>, rows: ReturnType<typeof backendScheduledPost>[] = []) {
  const bodies: Record<string, unknown>[] = [];
  server.use(
    ...scheduledPostHandlers({ rows }),
    ...sessionHandlers({ session }).handlers,
    http.get(api(`/api/sessions/${SESSION_ID}/plan`), ({ request }) => {
      const start = new URL(request.url).searchParams.get("start") ?? "";
      return HttpResponse.json({ start, end: start, accounts: [], items: [] });
    }),
    ...connectorHandlers([x, bsky]),
    sendResolver(async ({ request }) => {
      bodies.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json({ task_id: null, session });
    }),
  );
  renderChatPage(<PostDetailPage />);
  return bodies;
}

async function card() {
  return within((await screen.findAllByTestId("session-post-card"))[0]);
}

it("reads Published on the account it went out to, and offers Bluesky's own Queue on its tab", async () => {
  const sends = render(board({ state: "published", at: null, connection_ids: [x.id], post_id: "d1", sent: { [x.id]: "published" } }));
  const user = userEvent.setup();

  const view = await card();
  await waitFor(() => expect(view.getByText(/published/i)).toBeInTheDocument());
  expect(view.queryByRole("button", { name: QUEUE })).toBeNull();

  await user.click(view.getByRole("tab", { name: /me\.bsky\.social version/ }));
  await user.click(await view.findByRole("button", { name: QUEUE }));
  await waitFor(() => expect(sends).toHaveLength(1));
  expect(sends[0]).toMatchObject({ intent: "queue_post", post_ids: ["p1"], connection_ids: [bsky.id] });
}, 15000);

it("reads each tab's own standing: published on X, queued on Bluesky", async () => {
  render(board({
    state: "scheduled", at: "2026-11-30T09:00:00Z", connection_ids: [bsky.id], post_id: "d1",
    times: [{ connection_id: bsky.id, at: "2026-11-30T09:00:00Z" }], sent: { [x.id]: "published" },
  }));
  const user = userEvent.setup();

  const view = await card();
  // The card opens on All; the X tab reads X's own standing.
  await user.click(await view.findByRole("tab", { name: /^@me version/ }));
  await waitFor(() => expect(view.getByText(/published/i)).toBeInTheDocument());
  expect(view.queryByRole("button", { name: /Queue|Reschedule/ })).toBeNull();

  await user.click(view.getByRole("tab", { name: /me\.bsky\.social version/ }));
  await waitFor(() => expect(view.queryByText(/published/i)).toBeNull());
  expect(view.getByRole("button", { name: "Reschedule" })).toBeInTheDocument();
}, 15000);

it("still queues the whole post when none of its accounts is placed yet", async () => {
  const sends = render(board({ state: "draft_saved", at: null, connection_ids: [], post_id: "d1" }));
  const user = userEvent.setup();

  const view = await card();
  await user.click(view.getByRole("tab", { name: /me\.bsky\.social version/ }));
  await user.click(await view.findByRole("button", { name: QUEUE }));
  await waitFor(() => expect(sends).toHaveLength(1));
  expect(sends[0]).toMatchObject({ intent: "queue_post", post_ids: ["p1"] });
  expect(sends[0].connection_ids).toBeUndefined();
}, 15000);

it("publishes now from an account's tab to that account alone, though another of the card's needs a reconnect", async () => {
  const deadX = makeConnector({ id: x.id, platform: "x", platform_username: "me", token_status: "expired" });
  const sends = render(board({ state: "draft_saved", at: null, connection_ids: [], post_id: "d1" }));
  server.use(...connectorHandlers([deadX, bsky]));
  const user = userEvent.setup();

  const view = await card();
  await user.click(view.getByRole("tab", { name: /me\.bsky\.social version/ }));
  await user.click(await view.findByRole("button", { name: "More ways to place this post" }));
  await user.click(await screen.findByRole("menuitem", { name: "Publish now…" }));
  const dialog = await screen.findByRole("alertdialog");
  expect(dialog).toHaveTextContent("1 selected channel");
  expect(dialog).toHaveTextContent("me.bsky.social");
  await user.click(within(dialog).getByRole("button", { name: "Publish now" }));
  await waitFor(() => expect(sends).toHaveLength(1));
  expect(sends[0]).toMatchObject({ intent: "offer_publish", post_ids: ["p1"], connection_ids: [bsky.id] });
}, 15000);

it("heads the card with its channels and follows each tab's own account, not the one delivery queued on Bluesky", async () => {
  // After Bluesky was queued, the X tab showed Bluesky's name and avatar. The
  // header reads "2 channels"; the shown tab's account is its settings strip's.
  render(board({
    state: "scheduled", at: "2026-11-30T09:00:00Z", connection_ids: [bsky.id], post_id: "d1",
    times: [{ connection_id: bsky.id, at: "2026-11-30T09:00:00Z" }], sent: { [x.id]: "published" },
  }), [backendScheduledPost({ post_id: "d1", social_connection_id: bsky.id, status: "pending" })]);
  const user = userEvent.setup();

  const view = await card();
  await waitFor(() => expect(view.getByTestId("session-account-picker")).toHaveTextContent("2 channels"));
  // All has no network settings, as the composer's All channels.
  expect(view.queryByTestId("network-settings-panel")).toBeNull();
  await user.click(view.getByRole("tab", { name: /^@me version/ }));
  await waitFor(() => expect(view.getByTestId("network-settings-panel")).toHaveAttribute("data-platform", "x"));

  await user.click(view.getByRole("tab", { name: /me\.bsky\.social version/ }));
  await waitFor(() => expect(view.getByTestId("network-settings-panel")).toHaveAttribute("data-platform", "bluesky"));
}, 15000);

it("measures the X tab against X's 280 and offers its Community while Bluesky is the only live delivery", async () => {
  // (qafinal4 23/24): limits and Community read the one live delivery's account (Bluesky, 300).
  const text = "a".repeat(290);
  const session = board({
    state: "scheduled", at: "2026-11-30T09:00:00Z", connection_ids: [bsky.id], post_id: "d1",
    times: [{ connection_id: bsky.id, at: "2026-11-30T09:00:00Z" }],
  });
  session.posts[0].post = text;
  render(session, [backendScheduledPost({ post_id: "d1", social_connection_id: bsky.id, status: "pending" })]);

  const view = await card();
  await waitFor(() => expect(view.getByText(/Over the X limit/)).toBeInTheDocument());
  // The X tab's settings strip (under the text, not the header) offers its Community.
  await userEvent.setup().click(view.getByRole("tab", { name: /^@me version/ }));
  const strip = await view.findByTestId("network-settings-panel");
  expect(strip).toHaveAttribute("data-platform", "x");
  await userEvent.setup().click(within(strip).getAllByRole("button")[0]);
  // A field like every other setting's, its placeholder saying what goes in.
  expect(within(strip).getByRole("textbox", { name: "Community" })).toHaveAttribute("placeholder", "Paste community URL or ID");
}, 15000);

it("saves the X tab's typing as the shared text, never as the queued Bluesky account's own version", async () => {
  const saves: Record<string, unknown>[] = [];
  const session = board({
    state: "scheduled", at: "2026-11-30T09:00:00Z", connection_ids: [bsky.id], post_id: "d1",
    times: [{ connection_id: bsky.id, at: "2026-11-30T09:00:00Z" }],
  });
  render(session, [backendScheduledPost({ post_id: "d1", social_connection_id: bsky.id, status: "pending" })]);
  server.use(http.put(api(`/api/sessions/${SESSION_ID}/posts/:postId`), async ({ request }) => {
    saves.push((await request.json()) as Record<string, unknown>);
    return HttpResponse.json(session);
  }));
  const user = userEvent.setup();

  const view = await card();
  const body = await view.findByTestId("session-post-body");
  await waitFor(() => expect(body).not.toHaveAttribute("readonly"));
  await user.type(body, " More.");
  body.blur();
  await waitFor(() => expect(saves).toHaveLength(1));
  expect(saves[0]).toEqual({ post: "Tea, brewed slowly. More." });
}, 15000);

it("shows the published X tab read-only beside its published state", async () => {
  // Typing on the published X tab was kept on screen and never saved.
  render(board({
    state: "scheduled", at: "2026-11-30T09:00:00Z", connection_ids: [bsky.id], post_id: "d1",
    times: [{ connection_id: bsky.id, at: "2026-11-30T09:00:00Z" }], sent: { [x.id]: "published" },
  }), [backendScheduledPost({ post_id: "d1", social_connection_id: bsky.id, status: "pending" })]);
  const user = userEvent.setup();

  const view = await card();
  // All holds the text X already took: read-only there too.
  await waitFor(() => expect(view.getByText("Sent to @me, so the shared text can't change here.")).toBeInTheDocument());
  await user.click(view.getByRole("tab", { name: /^@me version/ }));
  await waitFor(() => expect(view.getByText(/Sent to this channel/)).toBeInTheDocument());
  expect(view.getByTestId("session-post-body")).toHaveAttribute("readonly");
  expect(view.getByText(/published/i)).toBeInTheDocument();
  expect(view.queryByText("Community")).toBeNull();

  await user.click(view.getByRole("tab", { name: /me\.bsky\.social version/ }));
  await waitFor(() => expect(view.queryByText(/Sent to this channel/)).toBeNull());
}, 15000);

it("keeps the X tab editable when only Bluesky went out", async () => {
  render(board({ state: "published", at: null, connection_ids: [bsky.id], post_id: "d1", sent: { [bsky.id]: "published" } }));

  const view = await card();
  const body = await view.findByTestId("session-post-body");
  await waitFor(() => expect(body).not.toHaveAttribute("readonly"));
  expect(view.queryByText(/Sent to this channel/)).toBeNull();
}, 15000);
