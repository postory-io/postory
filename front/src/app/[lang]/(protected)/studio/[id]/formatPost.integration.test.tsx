/**
 * A chat post card's Format: one click, the card's open edits saved first,
 * then one button turn naming the post (`intent: "format_post"`); off while the agent works or
 * when the post has no text; a credit refusal is the chat's limit notice, as Send's.
 */
import { http, HttpResponse, type HttpResponseResolver } from "msw";
import { beforeEach, expect, it, vi } from "vitest";
import { screen, userEvent, waitFor, within } from "@/test/render";
import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { setRouteParams } from "@/test/setup";
import { PostDetailPage } from "./page";
import { SESSION_ID, captured, renderChatPage, sendResolver, sessionHandlers, wirePost, wireSession, wireTask } from "./chatTestKit";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

beforeEach(() => setRouteParams({ id: SESSION_ID }));

function render(
  session: ReturnType<typeof wireSession>,
  options: { task?: ReturnType<typeof wireTask>; send?: HttpResponseResolver } = {},
) {
  const events: string[] = [];
  const bodies: Record<string, unknown>[] = [];
  server.use(
    ...sessionHandlers({ session, task: options.task }).handlers,
    http.put(api(`/api/sessions/${SESSION_ID}/posts/:postId`), async ({ request }) => {
      events.push(`save:${((await request.json()) as { post?: string }).post}`);
      return HttpResponse.json(session);
    }),
    sendResolver(options.send ?? (async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      bodies.push(body);
      events.push(`turn:${String(body.intent)}`);
      return HttpResponse.json({ task_id: null, session });
    })),
  );
  renderChatPage(<PostDetailPage />);
  return { events, bodies };
}

async function card() {
  return within((await screen.findAllByTestId("session-post-card"))[0]);
}

it("sits between Recreate and Copy, and its click sends the format turn for that post", async () => {
  const { bodies } = render(wireSession({ posts: [wirePost("p1", { post: "teh post with typo" })] }));
  const user = userEvent.setup();

  const view = await card();
  const button = await view.findByRole("button", { name: "Fix & Format" });
  const order = [...view.getByTestId("post-card-quick-bar").querySelectorAll("[data-quick]")].map((el) => el.getAttribute("data-quick"));
  expect(order.indexOf("format")).toBe(order.indexOf("recreate") + 1);
  expect(order.indexOf("copy")).toBe(order.indexOf("format") + 1);

  await user.click(button);
  await waitFor(() => expect(bodies).toHaveLength(1));
  expect(bodies[0]).toMatchObject({ intent: "format_post", post_ids: ["p1"], message: "Fix & Format" });
  expect(captured("chat_format_clicked")).toEqual([[{ account_count: 0, is_thread: false }]]);
}, 15000);

it("saves the card's unsaved typing before the turn goes", async () => {
  const { events } = render(wireSession({ posts: [wirePost("p1", { post: "Tea" })] }));
  const user = userEvent.setup();

  const view = await card();
  const body = await view.findByTestId("session-post-body");
  await waitFor(() => expect(body).not.toHaveAttribute("readonly"));
  await user.type(body, " time");
  await user.click(view.getByRole("button", { name: "Fix & Format" }));
  await waitFor(() => expect(events).toContain("turn:format_post"));
  expect(events).toEqual(["save:Tea time", "turn:format_post"]);
}, 15000);

it("is off with a reason when the post has no text", async () => {
  render(wireSession({ posts: [wirePost("p1", { post: "" })] }));
  const view = await card();
  expect(await view.findByRole("button", { name: "Fix & Format" })).toBeDisabled();
  // The hint span carries "No text to format" (a disabled button takes no pointer events).
  expect(view.getByTestId("post-card-format").closest("[data-slot=tooltip-trigger]")).not.toBeNull();
}, 15000);

it("is off while the agent works", async () => {
  render(wireSession({ posts: [wirePost("p1", { post: "Tea" })] }), { task: wireTask("processing") });
  const view = await card();
  await waitFor(() => expect(view.getByRole("button", { name: "Fix & Format" })).toBeDisabled());
}, 15000);

it("shows the chat's limit notice when the credits run out, as Send does", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  render(wireSession({ posts: [wirePost("p1", { post: "Tea" })] }), {
    send: () => HttpResponse.json(
      { detail: { code: "credit_limit", balance: 1, cost: 3, metric: "credits" } }, { status: 429 },
    ),
  });
  const user = userEvent.setup();
  const view = await card();
  await user.click(await view.findByRole("button", { name: "Fix & Format" }));
  expect(await screen.findByTestId("chat-limit-notice")).toBeInTheDocument();
}, 15000);
