import { http, HttpResponse } from "msw";
import { toast } from "sonner";
import { beforeEach, expect, it, vi } from "vitest";
import { screen, waitFor, userEvent } from "@/test/render";
import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { setRouteParams } from "@/test/setup";
import { PostDetailPage } from "./page";
import { SESSION_ID, renderChatPage, sendResolver, sessionHandlers, wirePost, wireSession } from "./chatTestKit";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

beforeEach(() => {
  setRouteParams({ id: SESSION_ID });
  vi.mocked(toast.error).mockClear();
});

// A one-post board shows no selection: these runs hold post 1 of two.
const pair = () => [wirePost("p1", { post: "Picked post" }), wirePost("p2", { post: "Other post" })];
const selected = () => wireSession({ posts: pair(), selected_post_id: "p1" });

it("drops the Post N chip on the × click, before the server answers", async () => {
  let release: () => void = () => {};
  const answered = new Promise<void>((resolve) => { release = resolve; });
  let sentIds: unknown = "unset";
  server.use(
    ...sessionHandlers({ session: selected() }).handlers,
    http.post(api(`/api/sessions/${SESSION_ID}/select-post`), async ({ request }) => {
      sentIds = ((await request.json()) as { post_ids: unknown }).post_ids;
      await answered;
      return HttpResponse.json(wireSession({ posts: pair() }));
    }),
  );
  const user = userEvent.setup();
  renderChatPage(<PostDetailPage />);

  await user.click(await screen.findByRole("button", { name: "Deselect post" }));
  expect(screen.queryByRole("button", { name: "Deselect post" })).not.toBeInTheDocument();
  await waitFor(() => expect(sentIds).toEqual([]));
  release();
  await waitFor(() => expect(sentIds).toEqual([]));
  expect(screen.queryByRole("button", { name: "Deselect post" })).not.toBeInTheDocument();
  expect(toast.error).not.toHaveBeenCalled();
});

it("puts the chip back and shows the error when the deselect fails", async () => {
  server.use(
    ...sessionHandlers({ session: selected() }).handlers,
    http.post(api(`/api/sessions/${SESSION_ID}/select-post`), () =>
      HttpResponse.json({ detail: "server error" }, { status: 500 })),
  );
  const user = userEvent.setup();
  renderChatPage(<PostDetailPage />);

  await user.click(await screen.findByRole("button", { name: "Deselect post" }));
  await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Could not select post. Try again."));
  expect(await screen.findByRole("button", { name: "Deselect post" })).toBeInTheDocument();
});

it("says a coded refusal and keeps it out of console.error", async () => {
  const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
  server.use(
    ...sessionHandlers({ session: selected() }).handlers,
    http.post(api(`/api/sessions/${SESSION_ID}/select-post`), () =>
      HttpResponse.json(
        { detail: "This post is no longer in this chat.", code: "post_not_selectable" },
        { status: 409 },
      )),
  );
  const user = userEvent.setup();
  renderChatPage(<PostDetailPage />);

  await user.click(await screen.findByRole("button", { name: "Deselect post" }));
  await waitFor(() => expect(toast.error).toHaveBeenCalledWith(
    "This post is no longer in this chat. Restore it from Post history to select it.",
  ));
  expect(await screen.findByRole("button", { name: "Deselect post" })).toBeInTheDocument();
  expect(consoleError).not.toHaveBeenCalledWith("Failed to select post:", expect.anything());
  consoleError.mockRestore();
});


/* ---- several posts selected ---------------------------------------------------------------- */

const three = () => [wirePost("p1", { post: "First" }), wirePost("p2", { post: "Second" }), wirePost("p3", { post: "Third" })];

/** `POST …/select-post` answering the list it was sent (one id the single key, as the server writes it);
 * `hold` keeps each answer until the test releases it, `log` names the order of every request. */
function echoSelect(log: string[], hold = false) {
  const bodies: { post_ids: string[] }[] = [];
  const releases: (() => void)[] = [];
  let inFlight = 0;
  let maxInFlight = 0;
  return {
    bodies,
    release: () => releases.shift()?.(),
    get maxInFlight() { return maxInFlight; },
    handler: http.post(api(`/api/sessions/${SESSION_ID}/select-post`), async ({ request }) => {
      const body = (await request.json()) as { post_ids: string[] };
      bodies.push(body);
      log.push("select");
      inFlight += 1;
      maxInFlight = Math.max(maxInFlight, inFlight);
      if (hold) await new Promise<void>((resolve) => releases.push(resolve));
      inFlight -= 1;
      const ids = body.post_ids;
      return HttpResponse.json(wireSession({
        posts: three(), selected_post_id: ids.length === 1 ? ids[0] : null, selected_post_ids: ids.length === 1 ? [] : ids,
      }));
    }),
  };
}

function sendLog(log: string[]) {
  const bodies: { message?: string; intent?: string }[] = [];
  return {
    bodies,
    handler: sendResolver(async ({ request }) => {
      bodies.push((await request.json()) as { message?: string; intent?: string });
      log.push("send");
      return HttpResponse.json({ task_id: null, session: wireSession({ posts: three() }) });
    }),
  };
}

it("shows no checkbox and no chip on a one-post board, whatever the server holds selected", async () => {
  server.use(...sessionHandlers({ session: wireSession({ posts: [wirePost("p1")], selected_post_id: "p1" }) }).handlers);
  renderChatPage(<PostDetailPage />);
  await screen.findByTestId("session-post-body");
  expect(screen.queryByRole("checkbox", { name: /Select post/ })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Deselect post" })).not.toBeInTheDocument();
});

it("shows no checkbox in a chat the user only reads", async () => {
  server.use(...sessionHandlers({ session: wireSession({ posts: three(), is_owner: false, selected_post_ids: ["p1", "p3"] }) }).handlers);
  renderChatPage(<PostDetailPage />);
  await waitFor(() => expect(screen.getAllByTestId("session-post-body")).toHaveLength(3));
  expect(screen.queryByRole("checkbox", { name: /Select post/ })).not.toBeInTheDocument();
  expect(screen.queryByText("Posts 1, 3")).not.toBeInTheDocument();
});

it("selects nothing on a click of the card's body", async () => {
  const log: string[] = [];
  const select = echoSelect(log);
  server.use(...sessionHandlers({ session: wireSession({ posts: three() }) }).handlers, select.handler);
  const user = userEvent.setup();
  renderChatPage(<PostDetailPage />);
  await waitFor(() => expect(screen.getAllByTestId("session-post-body")).toHaveLength(3));
  const body = screen.getAllByTestId("session-post-body")[1];
  await user.click(body.closest("[translate=no]") as HTMLElement);
  await user.click(body);
  expect(select.bodies).toEqual([]);
  expect(screen.getByRole("checkbox", { name: "Select post 2" })).not.toBeChecked();
});

it("writes fast ticks one at a time, each the newest list, and ends on the last one", async () => {
  const log: string[] = [];
  const select = echoSelect(log, true);
  server.use(...sessionHandlers({ session: wireSession({ posts: three() }) }).handlers, select.handler);
  const user = userEvent.setup();
  renderChatPage(<PostDetailPage />);

  await user.click(await screen.findByRole("checkbox", { name: "Select post 1" }));
  await user.click(screen.getByRole("checkbox", { name: "Select post 2" }));
  await user.click(screen.getByRole("checkbox", { name: "Select post 3" }));
  await user.click(screen.getByRole("checkbox", { name: "Select post 2" }));
  // Ticked on the click; the first write still waits for its answer and nothing else went.
  expect(screen.getByText("Posts 1, 3")).toBeInTheDocument();
  await waitFor(() => expect(select.bodies).toEqual([{ post_ids: ["p1"] }]));
  select.release();
  await waitFor(() => expect(select.bodies).toHaveLength(2));
  expect(select.bodies[1]).toEqual({ post_ids: ["p1", "p3"] });
  select.release();
  await waitFor(() => expect(screen.getByRole("checkbox", { name: "Select post 3" })).toBeChecked());
  expect(screen.getByRole("checkbox", { name: "Select post 1" })).toBeChecked();
  expect(screen.getByRole("checkbox", { name: "Select post 2" })).not.toBeChecked();
  expect(select.maxInFlight).toBe(1);
  expect(toast.error).not.toHaveBeenCalled();
});

it("sends a message only after the tick made just before it reached the server", async () => {
  const log: string[] = [];
  const select = echoSelect(log, true);
  const sends = sendLog(log);
  server.use(...sessionHandlers({ session: wireSession({ posts: three() }) }).handlers, select.handler, sends.handler);
  const user = userEvent.setup();
  renderChatPage(<PostDetailPage />);

  await user.type(await screen.findByTestId("chat-composer"), "make it shorter");
  await user.click(screen.getByRole("checkbox", { name: "Select post 1" }));
  await user.click(screen.getByRole("button", { name: "Send message" }));
  await waitFor(() => expect(select.bodies).toHaveLength(1));
  expect(sends.bodies).toEqual([]);
  select.release();
  await waitFor(() => expect(sends.bodies).toHaveLength(1));
  expect(log).toEqual(["select", "send"]);
  expect(sends.bodies[0]).toMatchObject({ message: "make it shorter" });
});

it("sends Recreate of several ticked posts as their words, never the board-wide recreate intent", async () => {
  const log: string[] = [];
  const select = echoSelect(log);
  const sends = sendLog(log);
  const ticked = wireSession({ posts: three(), selected_post_ids: ["p1", "p3"] });
  server.use(...sessionHandlers({ session: ticked }).handlers, select.handler, sends.handler);
  const user = userEvent.setup();
  renderChatPage(<PostDetailPage />);

  expect(await screen.findByText("Posts 1, 3")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Recreate" }));
  const item = await screen.findByRole("menuitem", { name: "Recreate…" }).catch(() => null);
  if (item) await user.click(item);
  await waitFor(() => expect(screen.getByTestId("chat-composer")).toHaveValue("Recreate posts 1 and 3"));
  await user.click(screen.getByRole("button", { name: "Send message" }));
  await waitFor(() => expect(sends.bodies).toHaveLength(1));
  expect(sends.bodies[0].message).toBe("Recreate posts 1 and 3");
  expect(sends.bodies[0].intent).toBeUndefined();
  expect(select.bodies).toEqual([]);
});
