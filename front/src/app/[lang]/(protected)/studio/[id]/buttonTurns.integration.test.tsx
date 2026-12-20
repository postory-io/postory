/**
 * The Studio page's own button turns — the card's Recreate and the archive offer —
 * say a refusal by its code, as the composer does, and never leave a rejection
 * unhandled. A card's Recreate… fills the composer and fires
 * nothing: sent unchanged it is the Recreate turn, edited a message.
 */
import { http, HttpResponse } from "msw";
import { toast } from "sonner";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { screen, waitFor, userEvent } from "@/test/render";
import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { setRouteParams } from "@/test/setup";
import { PostDetailPage } from "./page";
import { SESSION_ID, renderChatPage, selectPostHandler, sendResolver, sessionHandlers, wirePost, wireSession } from "./chatTestKit";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

const unhandled: unknown[] = [];
const onUnhandled = (reason: unknown) => { unhandled.push(reason); };

beforeEach(() => {
  setRouteParams({ id: SESSION_ID });
  vi.mocked(toast).mockClear();
  vi.mocked(toast.error).mockClear();
  unhandled.length = 0;
  process.on("unhandledRejection", onUnhandled);
});

afterEach(() => {
  process.off("unhandledRejection", onUnhandled);
});

const GENERATING = "This chat is still finishing its last reply. Try again in a moment.";

/** `POST …/messages` refusing every turn with `chat_generating`; counts the attempts. */
function busySend() {
  const sends = { count: 0 };
  return {
    sends,
    handler: sendResolver(() => {
      sends.count += 1;
      return HttpResponse.json(
        { detail: "busy", code: "chat_generating" },
        { status: 409 },
      );
    }),
  };
}

/** The card's Recreate…: its words land in the composer, nothing is sent; then the user's Send. */
async function openCardRecreate(user: ReturnType<typeof userEvent.setup>, index = 0) {
  // A full suite's load can hold the menu past the 1 s default (the open copy's gate went red on it).
  await user.click((await screen.findAllByRole("button", { name: "Recreate post" }, { timeout: 3000 }))[index]);
  await user.click(await screen.findByRole("menuitem", { name: "Recreate…" }, { timeout: 3000 }));
}

async function sendComposer(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole("button", { name: "Send message" }));
}

it("says the chat is busy when the selected card's Recreate is refused", async () => {
  const busy = busySend();
  const selected = wireSession({ posts: [wirePost("p1")], selected_post_id: "p1" });
  server.use(
    ...sessionHandlers({ session: selected }).handlers,
    busy.handler,
    selectPostHandler(selected),
  );
  const user = userEvent.setup();
  renderChatPage(<PostDetailPage />);

  await openCardRecreate(user);
  await waitFor(() => expect(screen.getByTestId("chat-composer")).toHaveValue("Recreate post 1"));
  await sendComposer(user);
  await waitFor(() => expect(toast).toHaveBeenCalledWith(GENERATING), { timeout: 6000 });
  expect(busy.sends.count).toBe(3);
  expect(unhandled).toEqual([]);
}, 15000);

it("says a turn is running when the unselected card's select is refused, and sends nothing", async () => {
  const busy = busySend();
  server.use(
    ...sessionHandlers({ session: wireSession({ posts: [wirePost("p1")] }) }).handlers,
    busy.handler,
    http.post(api(`/api/sessions/${SESSION_ID}/select-post`), () =>
      HttpResponse.json({ detail: "busy", code: "generation_in_progress" }, { status: 409 })),
  );
  const user = userEvent.setup();
  renderChatPage(<PostDetailPage />);

  await openCardRecreate(user);
  await waitFor(() => expect(screen.getByTestId("chat-composer")).toHaveValue("Recreate post 1"));
  await sendComposer(user);
  await waitFor(() =>
    expect(toast.error).toHaveBeenCalledWith("Generation in progress. Try again when it finishes."));
  expect(busy.sends.count).toBe(0);
  expect(unhandled).toEqual([]);
});

it("says the chat is busy when the archive offer is refused", async () => {
  const busy = busySend();
  server.use(
    ...sessionHandlers({
      session: {
        ...wireSession({ posts: [wirePost("p1"), wirePost("p2")] }),
        archive_offer: { offer_id: "o1", kind: "manage", posts: [
          { session_post_id: "p1", preview: "one", connection_ids: [] },
          { session_post_id: "p2", preview: "two", connection_ids: [] },
        ] },
      } as ReturnType<typeof wireSession>,
    }).handlers,
    busy.handler,
  );
  const user = userEvent.setup();
  renderChatPage(<PostDetailPage />);

  await user.click(await screen.findByRole("button", { name: "Archive 2 posts" }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith(GENERATING), { timeout: 6000 });
  expect(unhandled).toEqual([]);
}, 15000);

const STALE = "This post is no longer in this chat. Restore it from Post history to select it.";

/** `POST …/select-post` that records each body; `refuse` answers post_not_selectable. */
function selectRecorder(refuse: boolean, session: ReturnType<typeof wireSession>) {
  const bodies: unknown[] = [];
  return {
    bodies,
    handler: http.post(api(`/api/sessions/${SESSION_ID}/select-post`), async ({ request }) => {
      bodies.push(await request.json());
      return refuse
        ? HttpResponse.json({ detail: "This post is no longer in this chat.", code: "post_not_selectable" }, { status: 409 })
        : HttpResponse.json(session);
    }),
  };
}

/** `POST …/messages` that records each body and accepts it. */
function sendRecorder(session: ReturnType<typeof wireSession>) {
  const bodies: { message?: string; intent?: string }[] = [];
  return {
    bodies,
    handler: sendResolver(async ({ request }) => {
      bodies.push((await request.json()) as { message?: string; intent?: string });
      return HttpResponse.json({ task_id: null, session });
    }),
  };
}

it("refuses the selected card's Recreate when another tab archived it: no turn, the card drops", async () => {
  // This tab still shows p1 selected; another tab archived it, so the server's
  // selection is null and only p2 is live. Recreate must not reach /messages,
  // where it would replace p2, a post the user never chose.
  const stale = wireSession({ posts: [wirePost("p1", { post: "Archived elsewhere" }), wirePost("p2", { post: "Kept post" })], selected_post_id: "p1" });
  const fresh = wireSession({ posts: [wirePost("p2", { post: "Kept post" })] });
  const select = selectRecorder(true, fresh);
  const sends = sendRecorder(fresh);
  // The read drops p1 only once this tab has asked to select it: a refetch before the click (a loaded suite)
  // took the card away with its menu.
  const read = http.get(api(`/api/sessions/${SESSION_ID}`), () => HttpResponse.json(select.bodies.length ? fresh : stale));
  server.use(read, ...sessionHandlers({ session: stale }).handlers, select.handler, sends.handler);
  const user = userEvent.setup();
  renderChatPage(<PostDetailPage />);

  await waitFor(() => expect(screen.getAllByTestId("session-post-body")).toHaveLength(2));
  await openCardRecreate(user, 0);
  await waitFor(() => expect(screen.getByTestId("chat-composer")).toHaveValue("Recreate post 1"));
  await sendComposer(user);

  await waitFor(() => expect(toast.error).toHaveBeenCalledWith(STALE));
  expect(select.bodies).toEqual([{ post_ids: ["p1"] }]);
  await waitFor(() => expect(screen.getAllByTestId("session-post-body")).toHaveLength(1));
  expect((screen.getByTestId("session-post-body") as HTMLTextAreaElement).value).toBe("Kept post");
  expect(sends.bodies).toEqual([]);
  expect(unhandled).toEqual([]);
});

it("recreates a live selected card: its select goes first, then the recreate turn", async () => {
  const selected = wireSession({ posts: [wirePost("p1")], selected_post_id: "p1" });
  const select = selectRecorder(false, selected);
  const sends = sendRecorder(selected);
  server.use(...sessionHandlers({ session: selected }).handlers, select.handler, sends.handler);
  const user = userEvent.setup();
  renderChatPage(<PostDetailPage />);

  await openCardRecreate(user);
  const field = screen.getByTestId("chat-composer");
  await waitFor(() => expect(field).toHaveValue("Recreate post 1"));
  await waitFor(() => expect(field).toHaveFocus());
  expect(sends.bodies).toEqual([]);
  await sendComposer(user);
  await waitFor(() => expect(sends.bodies).toHaveLength(1));
  expect(select.bodies).toEqual([{ post_ids: ["p1"] }]);
  expect(sends.bodies[0]).toMatchObject({ message: "Recreate post 1", intent: "recreate" });
});

// "Recreate with Grok" left the chat's model chip on Grok and the next turn ran on Grok.
it("runs a card's Recreate with <model> on that model once; the chat's next turn keeps its own", async () => {
  const selected = wireSession({ posts: [wirePost("p1")], selected_post_id: "p1" });
  const select = selectRecorder(false, selected);
  const sends = sendRecorder(selected);
  server.use(...sessionHandlers({ session: selected }).handlers, select.handler, sends.handler);
  const user = userEvent.setup();
  renderChatPage(<PostDetailPage />);

  await user.click((await screen.findAllByRole("button", { name: "Recreate post" }))[0]);
  (await screen.findByRole("menuitem", { name: "Recreate with…" })).focus();
  await user.keyboard("{ArrowRight}");
  (await screen.findByRole("menuitem", { name: "Gemini Flash" })).focus();
  await user.keyboard("{Enter}");
  const field = screen.getByTestId("chat-composer");
  await waitFor(() => expect(field).toHaveValue("Recreate post 1 with Gemini Flash"));
  await sendComposer(user);
  await waitFor(() => expect(sends.bodies).toHaveLength(1));
  expect(sends.bodies[0]).toMatchObject({ intent: "recreate", model: { slug: "gemini-flash", picked: true }, model_once: true });

  await user.type(field, "shorter please");
  await sendComposer(user);
  await waitFor(() => expect(sends.bodies).toHaveLength(2));
  // The chat's own model (the session's Claude Sonnet), never the one-off.
  expect((sends.bodies[1] as { model?: { slug: string } }).model?.slug).toBe("claude-sonnet");
  expect(sends.bodies[1]).not.toHaveProperty("model_once");
});

it("sends an edited Recreate… as a plain message, with no select and no intent", async () => {
  const selected = wireSession({ posts: [wirePost("p1")], selected_post_id: "p1" });
  const select = selectRecorder(false, selected);
  const sends = sendRecorder(selected);
  server.use(...sessionHandlers({ session: selected }).handlers, select.handler, sends.handler);
  const user = userEvent.setup();
  renderChatPage(<PostDetailPage />);

  await openCardRecreate(user);
  const field = screen.getByTestId("chat-composer");
  await waitFor(() => expect(field).toHaveValue("Recreate post 1"));
  await user.type(field, ", shorter");
  await sendComposer(user);
  await waitFor(() => expect(sends.bodies).toHaveLength(1));
  expect(sends.bodies[0].message).toBe("Recreate post 1, shorter");
  expect(sends.bodies[0].intent).toBeUndefined();
  expect(select.bodies).toEqual([]);
});

it("keeps what the user typed under a Recreate…, and a cleared one sends nothing", async () => {
  const board = wireSession({ posts: [wirePost("p1")] });
  const sends = sendRecorder(board);
  server.use(...sessionHandlers({ session: board }).handlers, sends.handler);
  const user = userEvent.setup();
  renderChatPage(<PostDetailPage />);

  const field = await screen.findByTestId("chat-composer");
  await user.type(field, "make it fun");
  await openCardRecreate(user);
  await waitFor(() => expect(field).toHaveValue("Recreate post 1\nmake it fun"));
  await user.clear(field);
  expect(screen.getByRole("button", { name: "Send message" })).toBeDisabled();
  expect(sends.bodies).toEqual([]);
});

// An empty Send used to run a paid Recreate of the board.
it("holds an empty Send: nothing is sent, nothing recreated", async () => {
  const board = wireSession({ posts: [wirePost("p1")] });
  const sends = sendRecorder(board);
  server.use(...sessionHandlers({ session: board }).handlers, sends.handler);
  const user = userEvent.setup();
  renderChatPage(<PostDetailPage />);

  await waitFor(() => expect(screen.getAllByTestId("session-post-body")).toHaveLength(1));
  const send = screen.getByTestId("chat-send");
  expect(send).toBeDisabled();
  await user.click(send);
  expect(sends.bodies).toEqual([]);
});

it("archives only through the archive offer: its click sends the offer's id", async () => {
  const offered = {
    ...wireSession({ posts: [wirePost("p1"), wirePost("p2")] }),
    archive_offer: { offer_id: "o1", kind: "manage", posts: [{ session_post_id: "p1", preview: "one", connection_ids: [] }] },
  } as ReturnType<typeof wireSession>;
  const sends = sendRecorder(wireSession({ posts: [wirePost("p2")] }));
  server.use(...sessionHandlers({ session: offered }).handlers, sends.handler);
  const user = userEvent.setup();
  renderChatPage(<PostDetailPage />);

  expect((await screen.findByTestId("archive-offer")).textContent).toContain("one");
  await user.click(screen.getByRole("button", { name: "Archive post" }));
  await waitFor(() => expect(sends.bodies).toHaveLength(1));
  expect(sends.bodies[0]).toMatchObject({ message: "Archive post", intent: "archive_posts", offer_id: "o1" });
  expect(sends.bodies[0]).not.toHaveProperty("post_ids");
});

it("an archive offer's Cancel archives nothing and reads cancelled", async () => {
  const offer = { offer_id: "o1", kind: "manage", posts: [{ session_post_id: "p1", preview: "one", connection_ids: [] }] };
  const offered = { ...wireSession({ posts: [wirePost("p1")] }), archive_offer: offer } as ReturnType<typeof wireSession>;
  const sends = sendRecorder(offered);
  const dismissed: string[] = [];
  server.use(
    ...sessionHandlers({ session: offered }).handlers,
    sends.handler,
    http.post(api(`/api/sessions/${SESSION_ID}/archive-offers/:offerId/dismiss`), ({ params }) => {
      dismissed.push(String(params.offerId));
      return HttpResponse.json({ ...offered, archive_offer: { ...offer, dismissed: true } });
    }),
  );
  const user = userEvent.setup();
  renderChatPage(<PostDetailPage />);

  await user.click(await screen.findByRole("button", { name: "Cancel" }));
  expect(await screen.findByTestId("archive-offer-dismissed")).toBeInTheDocument();
  expect(dismissed).toEqual(["o1"]);
  expect(sends.bodies).toEqual([]);
});
