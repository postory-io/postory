/**
 * A board card's Queue or Publish now on an account that needs reconnecting
 * (Queue on a revoked X account answered only a generic refusal)
 * sends no turn: a sticky toast names the account and offers Reconnect now.
 * A live account's Queue is sent as before; Save as draft is never held.
 */
import { http, HttpResponse } from "msw";
import { toast } from "sonner";
import { beforeEach, expect, it, vi } from "vitest";
import { screen, userEvent, waitFor, within } from "@/test/render";
import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { setRouteParams } from "@/test/setup";
import { makeConnector } from "@/test/factories/connectors";
import { networksCatalogWithout } from "@/test/factories/networks";
import { setNetworksCatalog } from "@/lib/networkLimits";
import { connectorHandlers } from "@/test/msw/handlers/account";
import { scheduledPostHandlers } from "@/test/msw/handlers/scheduledPosts";
import { PostDetailPage } from "./page";
import { SESSION_ID, renderChatPage, sendResolver, sessionHandlers, wirePost, wireSession } from "./chatTestKit";

/** The card's Queue button, with or without its next free slot ("Queue · Mon 9:00"). */
const QUEUE = /^Queue( · .+)?$/;

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

beforeEach(() => {
  setRouteParams({ id: SESSION_ID });
  vi.mocked(toast.error).mockClear();
});

const deadX = makeConnector({ platform: "x", platform_username: "gone", token_status: "revoked" });
const liveX = makeConnector({ platform: "x", platform_username: "me", token_status: "valid" });
const deadThreads = makeConnector({ platform: "threads", platform_username: "th", token_status: "expired" });
const liveBsky = makeConnector({ platform: "bluesky", platform_username: "me.bsky.social", token_status: "valid" });

function render(main: { id: string }, connectors: ReturnType<typeof makeConnector>[], targets: string[] = [], saved = true) {
  const session = wireSession({
    social_connection_id: main.id,
    posts: [{
      ...wirePost("p1", {
        post: "Tea, brewed slowly.", social_connection_id: main.id,
        per_connection_settings: Object.fromEntries(targets.map((id) => [id, { target: true }])),
      }),
      ...(saved ? {
        saved_draft_id: "d1",
        placement: { state: "draft_saved", at: null, connection_ids: [], post_id: "d1" },
      } : {}),
    } as unknown as ReturnType<typeof wirePost>],
  });
  const bodies: Record<string, unknown>[] = [];
  server.use(
    ...scheduledPostHandlers({ rows: [] }),
    ...sessionHandlers({ session }).handlers,
    http.get(api(`/api/sessions/${SESSION_ID}/plan`), ({ request }) => {
      const start = new URL(request.url).searchParams.get("start") ?? "";
      return HttpResponse.json({ start, end: start, accounts: [], items: [] });
    }),
    ...connectorHandlers(connectors),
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

const sticky = expect.objectContaining({ duration: Infinity, position: "top-center", closeButton: true, action: expect.objectContaining({ label: "Reconnect now" }) });

it("holds Queue on a revoked account: the toast says reconnect, no turn is sent", async () => {
  const sends = render(deadX, [deadX]);
  const user = userEvent.setup();

  await user.click(await (await card()).findByRole("button", { name: QUEUE }));
  await waitFor(() => expect(toast.error).toHaveBeenCalledWith(
    "Your X channel @gone needs to be reconnected before I can schedule this post.", sticky,
  ));
  expect(sends).toEqual([]);
});

it("holds Publish now on a revoked account, worded for publishing", async () => {
  const sends = render(deadX, [deadX]);
  const user = userEvent.setup();

  const view = await card();
  await user.click(await view.findByRole("button", { name: "More ways to place this post" }));
  await user.click(await screen.findByRole("menuitem", { name: /Publish now/ }));
  await waitFor(() => expect(toast.error).toHaveBeenCalledWith(
    "Your X channel @gone needs to be reconnected before you can publish.", sticky,
  ));
  expect(sends).toEqual([]);
});

it("names every dead account of a multi-account card and sends nothing", async () => {
  const sends = render(deadX, [deadX, deadThreads, liveBsky], [deadThreads.id, liveBsky.id]);
  const user = userEvent.setup();

  await user.click(await (await card()).findByRole("button", { name: QUEUE }));
  await waitFor(() => expect(toast.error).toHaveBeenCalledWith(
    "Your channels X @gone and Threads @th need to be reconnected before I can schedule this post.", sticky,
  ));
  expect(sends).toEqual([]);
});

it("queues a live account as before", async () => {
  const sends = render(liveX, [liveX]);
  const user = userEvent.setup();

  await user.click(await (await card()).findByRole("button", { name: QUEUE }));
  await waitFor(() => expect(sends).toHaveLength(1));
  expect(sends[0]).toMatchObject({ intent: "queue_post", post_ids: ["p1"] });
  expect(toast.error).not.toHaveBeenCalled();
});

it("still saves a draft on a revoked account", async () => {
  // A card not saved yet: its Save as draft icon at the top, between Open in editor and Delete
  // (a saved draft has none) — the footer is the issues and Queue alone.
  const sends = render(deadX, [deadX], [], false);
  const user = userEvent.setup();

  const view = await card();
  const save = await view.findByRole("button", { name: "Save as draft" });
  expect(save).toHaveAttribute("data-testid", "post-card-top-save");
  expect(view.getAllByTestId(/^post-card-top-/).map((b) => b.dataset.testid)).toEqual(["post-card-top-open", "post-card-top-save", "post-card-top-delete"]);
  expect(view.queryByTestId("session-post-save-draft")).toBeNull();
  await user.click(save);
  await waitFor(() => expect(sends).toHaveLength(1));
  expect(sends[0]).toMatchObject({ intent: "save_post" });
});

it("hands the focus to Queue once Save as draft has saved the post and goes", async () => {
  render(liveX, [liveX], [], false);
  const saved = wireSession({
    social_connection_id: liveX.id,
    posts: [{
      ...wirePost("p1", { post: "Tea, brewed slowly.", social_connection_id: liveX.id }),
      saved_draft_id: "d1",
      placement: { state: "draft_saved", at: null, connection_ids: [], post_id: "d1" },
    } as unknown as ReturnType<typeof wirePost>],
  });
  // Saved from the send on: a read before it still answers the unsaved card.
  server.use(sendResolver(() => {
    server.use(...sessionHandlers({ session: saved }).handlers);
    return HttpResponse.json({ task_id: null, session: saved });
  }));
  const user = userEvent.setup();

  const view = await card();
  await user.click(await view.findByRole("button", { name: "Save as draft" }));
  await waitFor(() => expect(view.queryByRole("button", { name: "Save as draft" })).toBeNull());
  await waitFor(() => expect(view.getByTestId("queue-main")).toHaveFocus());
});

it("offers no Queue or Publish now on a network the user's catalog lacks (preview access gone, S5-T3)", async () => {
  // A catalog without Instagram: a demoted reviewer's row.
  setNetworksCatalog(networksCatalogWithout("instagram"));
  const ig = makeConnector({ platform: "instagram", platform_username: "shop", token_status: "valid" });
  const sends = render(ig, [ig]);

  const post = await card();
  expect(await post.findByTestId("placing-network-unavailable")).toHaveTextContent(
    /^Instagram isn't available to your account yet$/,
  );
  expect(post.queryByRole("button", { name: QUEUE })).toBeNull();
  expect(sends).toEqual([]);
});
