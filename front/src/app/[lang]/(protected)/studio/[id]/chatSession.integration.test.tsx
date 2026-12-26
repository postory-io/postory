/**
 * `/studio/[id]` — load, send, poll and the pending-bubble contract.
 *
 * The real page, the real router, the real service transformers; only HTTP is
 * faked. Every case here guards a branch of a hand-rolled state machine over a
 * BILLABLE Celery run, so the assertions are on call COUNTS as much as on DOM.
 */
import { StrictMode } from "react";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import analytics from "@/lib/analytics";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { server } from "@/test/msw/server";
import { captureRequests } from "@/test/msw/record";
import { setRouteParams } from "@/test/setup";
import { serverError } from "@/test/factories/errors";
import { makeUser } from "@/test/factories/user";
import { api } from "@/test/msw/base";
import { connectorHandlers } from "@/test/msw/handlers/account";
import { makeConnector } from "@/test/factories/connectors";
import { http, HttpResponse } from "msw";

import { PostDetailPage } from "./page";
import {
  SESSION_ID,
  captured as capture,
  idle,
  renderChatPage,
  sendHandler,
  sendMessageAs as send,
  sendResolver,
  sessionHandlers,
  steeredChat,
  wire,
  wirePost,
  wireSession,
  wireTask,
} from "./chatTestKit";

vi.mock("@/hooks/chat/waitingPoll", async (real) => (await import("./quickWaitingPoll")).quickWaitingPoll(await real()));

const processing = vi.hoisted(() => ({ add: vi.fn(), remove: vi.fn() }));
vi.mock("@/contexts/ProcessingSessionContext", () => ({
  useProcessingSession: () => ({
    processingSessionIds: new Set<string>(),
    addProcessingSession: processing.add,
    removeProcessingSession: processing.remove,
    setProcessingSessions: vi.fn(),
  }),
  ProcessingSessionProvider: ({ children }: { children: React.ReactNode }) => children,
}));

beforeEach(() => setRouteParams({ id: SESSION_ID }));

describe("cold load", () => {
  it("hides saved ADK thoughts while keeping tool progress and the answer", async () => {
    server.use(...sessionHandlers({
      session: wireSession({ messages: [
        wire.user("make a post"),
        wire.thought("I should inspect private context first"),
        wire.tool("create_post"),
        wire.agent("Here are three options"),
      ] }),
      task: wireTask("none"),
    }).handlers);

    renderChatPage(<PostDetailPage />);
    const transcript = within(await screen.findByTestId("chat-transcript"));
    await waitFor(() => expect(transcript.getByText("Here are three options")).toBeInTheDocument());
    expect(transcript.getByText("make a post")).toBeInTheDocument();
    expect(transcript.getByText("Created the post")).toBeInTheDocument();
    expect(transcript.queryByText("Thinking")).not.toBeInTheDocument();
    expect(transcript.queryByText("I should inspect private context first")).not.toBeInTheDocument();
  });

  it("Renders the stored thread in order and starts no polling when no task is running", async () => {
    const routes = sessionHandlers({
      session: wireSession({
        messages: [wire.user("first"), wire.agent("second"), wire.user("third")],
      }),
      task: wireTask("none"),
    });
    server.use(...routes.handlers);

    renderChatPage(<PostDetailPage />);
    expect(screen.getByText("Loading session...")).toBeInTheDocument();

    await waitFor(() => expect(screen.getByTestId("chat-transcript")).toBeInTheDocument());
    // Scoped to the transcript: the project header also shows the first user
    // message (it is the fallback project title), and it is not a bubble.
    const transcript = within(screen.getByTestId("chat-transcript"));
    await waitFor(() => expect(transcript.getByText("first")).toBeInTheDocument());
    const bubbles = transcript.getAllByText(/^(first|second|third)$/);
    expect(bubbles.map((b) => b.textContent)).toEqual(["first", "second", "third"]);

    // syncFromSession pushed the session's model onto the composer's format pill.
    expect(screen.getByTestId("composer-model-pill")).toHaveAccessibleName(/Sonnet/);

    // No task: the page read each once and never asks again.
    await idle();
    expect(routes.calls).toEqual({ session: 1, task: 1 });
  });

  it("A 404 session shows the removed-session screen without reporting an error", async () => {
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    server.use(
      http.get(api(`/api/sessions/${SESSION_ID}`), () =>
        HttpResponse.json({ detail: "Not found" }, { status: 404 }),
      ),
      http.get(api(`/api/sessions/${SESSION_ID}/task`), () =>
        HttpResponse.json({ detail: "Not found" }, { status: 404 }),
      ),
      // The composer's image settings read the models on every verified render: an unhandled
      // request would be the console error this test rules out.
      http.get(api("/api/images/models"), () =>
        HttpResponse.json({ models: [], default_model: null, aspects: ["1:1"], match_aspects: [], prompt_max: 2000 }),
      ),
      // So do its video settings: on a slow runner the read lands inside the test (GitHub CI).
      http.get(api("/api/videos/models"), () =>
        HttpResponse.json({ default_aspect: "9:16", default_model: "x", models: [], upscalers: [], changers: [],
          prompt_max: 2000, ui_durations: [] }),
      ),
    );

    renderChatPage(<PostDetailPage />);

    await waitFor(() =>
      expect(screen.getByText("This chat was removed or doesn’t exist.")).toBeInTheDocument(),
    );
    expect(screen.getByRole("link", { name: "Start a new chat" })).toHaveAttribute("href", "/app");
    expect(errorSpy).not.toHaveBeenCalled();
    expect(capture("session_load_failed")).toHaveLength(0);
    expect(analytics.captureException).not.toHaveBeenCalled();
  });

  it("A 500 on load shows the retry screen and reports the http status", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    server.use(
      http.get(api(`/api/sessions/${SESSION_ID}`), () => serverError()),
      http.get(api(`/api/sessions/${SESSION_ID}/task`), () => HttpResponse.json(wireTask("none"))),
    );

    renderChatPage(<PostDetailPage />);

    await waitFor(() =>
      expect(screen.getByText(/Failed to load session/i)).toBeInTheDocument(),
    );
    expect(screen.getByRole("button", { name: /Try again/i })).toBeInTheDocument();
    expect(capture("session_load_failed")[0]?.[0]).toMatchObject({ http_status: 500 });
  });
});

describe("send + poll", () => {
  it("An optimistic bubble appears at once and is replaced by the finished run", async () => {
    const user = userEvent.setup();
    const loaded = wireSession({ messages: [wire.agent("hello")] });
    const midRun = wireSession({
      messages: [wire.agent("hello"), wire.user("hi"), wire.thought("internal planning"), wire.tool("create_post")],
    });
    const done = wireSession({
      messages: [
        wire.agent("hello"),
        wire.user("hi"),
        wire.thought("internal planning"),
        wire.tool("create_post"),
        wire.agent("all done"),
      ],
    });
    const chat = steeredChat(loaded);
    server.use(...chat.handlers);

    renderChatPage(<PostDetailPage />);
    await waitFor(() => expect(screen.getByText("hello")).toBeInTheDocument());

    await send(user, "hi");
    // Optimistic: visible before any poll has resolved. In the transcript: the
    // header takes "hi" as its fallback title once a slow run catches up.
    expect(within(screen.getByTestId("chat-transcript")).getByText("hi")).toBeInTheDocument();
    expect(capture("chat_message_sent")[0]?.[0]).toMatchObject({ message_length: 2 });

    chat.now(midRun, "processing");
    await waitFor(() => expect(screen.getByText("Creating post...")).toHaveClass("shimmer-text"));
    expect(screen.queryByText("Thinking")).not.toBeInTheDocument();
    expect(screen.queryByText("internal planning")).not.toBeInTheDocument();

    chat.now(done, "completed");
    expect(await screen.findByText("all done")).toBeInTheDocument();
    expect(screen.queryByText("internal planning")).not.toBeInTheDocument();
    // Pending cleared: exactly one "hi" bubble (the server's), not two. Scoped to
    // the transcript — the header repeats it as the fallback project title.
    expect(within(screen.getByTestId("chat-transcript")).getAllByText("hi")).toHaveLength(1);

    // The turn is over: no read after it.
    const after = chat.calls.task;
    await idle();
    expect(chat.calls.task).toBe(after);
  });

  it("the composer follows the model the turn ended on when the system changed it", async () => {
    // The turn started on the default Claude, the keys refused, the
    // fallback answered and the session now names it: so does the chip.
    const user = userEvent.setup();
    const loaded = wireSession({ messages: [wire.agent("hello")] });
    const done = wireSession({
      messages: [wire.agent("hello"), wire.user("hi"), wire.agent("all done")],
      model: { slug: "gemini-flash", name: "Gemini Flash" },
    });
    const routes = sessionHandlers({
      session: [loaded, loaded, done],
      task: [wireTask("none"), wireTask("processing"), wireTask("completed")],
    });
    server.use(...routes.handlers, sendHandler("t1", loaded));

    renderChatPage(<PostDetailPage />);
    await waitFor(() => expect(screen.getByText("hello")).toBeInTheDocument());
    expect(screen.getByTestId("composer-model-pill")).toHaveAccessibleName(/^Model: Claude Sonnet$/);

    await send(user, "hi");
    await waitFor(() => expect(screen.getByText("all done")).toBeInTheDocument());
    await waitFor(() => expect(screen.getByTestId("composer-model-pill")).toHaveAccessibleName(/^Model: Gemini/));
  });

  it("A chat opened from Home resumes its running turn with no send, and follows its model though the default shown was stale", async () => {
    // The keys went EMPTY in another process; this page's references
    // still said Sonnet, the session already named the fallback its turn resolved to.
    const fallback = { slug: "gemini-flash", name: "Gemini Flash" };
    const running = wireSession({ messages: [wire.user("hi")], model: fallback });
    const done = wireSession({ messages: [wire.user("hi"), wire.agent("all done")], model: fallback });
    const routes = sessionHandlers({
      session: [running, running, done],
      task: [wireTask("processing"), wireTask("processing"), wireTask("completed")],
    });
    server.use(...routes.handlers);
    const requests = captureRequests();

    renderChatPage(<PostDetailPage />, { references: { defaultModelSlug: "claude-sonnet" } });
    await waitFor(() => expect(screen.getByTestId("composer-model-pill")).toHaveAccessibleName(/^Model: Claude Sonnet$/));
    await waitFor(() => expect(screen.getByText("all done")).toBeInTheDocument());
    await waitFor(() => expect(screen.getByTestId("composer-model-pill")).toHaveAccessibleName(/^Model: Gemini/));
    expect(await requests.count("/messages")).toBe(0);
  });

  it("the user's own pick stays when the turn ends on another model", async () => {
    const user = userEvent.setup();
    const picked = { slug: "claude-sonnet", name: "Claude Sonnet", picked: true };
    const loaded = wireSession({ messages: [wire.agent("hello")], model: picked });
    const done = wireSession({
      messages: [wire.agent("hello"), wire.user("hi"), wire.agent("all done")],
      model: { slug: "gemini-flash", name: "Gemini Flash" },
    });
    const routes = sessionHandlers({
      session: [loaded, loaded, done],
      task: [wireTask("none"), wireTask("processing"), wireTask("completed")],
    });
    server.use(...routes.handlers, sendHandler("t1", loaded));

    renderChatPage(<PostDetailPage />, { references: { defaultModelSlug: "gemini-flash" } });
    await waitFor(() => expect(screen.getByText("hello")).toBeInTheDocument());
    expect(screen.getByTestId("composer-model-pill")).toHaveAccessibleName(/^Model: Claude Sonnet$/);

    await send(user, "hi");
    await waitFor(() => expect(screen.getByText("all done")).toBeInTheDocument());
    await new Promise((r) => setTimeout(r, 100));
    expect(screen.getByTestId("composer-model-pill")).toHaveAccessibleName(/^Model: Claude Sonnet$/);
  });

  it("The optimistic bubble survives a poll whose session has not caught up", async () => {
    const user = userEvent.setup();
    const loaded = wireSession({ messages: [wire.agent("hello")] });
    const lagging = wireSession({ messages: [wire.agent("hello"), wire.tool("intent_router")] });
    const caughtUp = wireSession({
      messages: [wire.agent("hello"), wire.user("hi"), wire.agent("done")],
    });
    const chat = steeredChat(loaded);
    server.use(...chat.handlers);

    renderChatPage(<PostDetailPage />);
    await waitFor(() => expect(screen.getByText("hello")).toBeInTheDocument());
    await send(user, "hi");

    // Two reads of a transcript with no user message yet (its intent_router step stays hidden before the unmerged
    // send: MessageList's activeToolCallIndex): the bubble must NOT be cleared.
    chat.now(lagging, "processing");
    const before = chat.calls.session;
    await waitFor(() => expect(chat.calls.session).toBeGreaterThan(before + 1));
    expect(within(screen.getByTestId("chat-transcript")).getByText("hi")).toBeInTheDocument();

    chat.now(caughtUp, "completed");
    expect(await screen.findByText("done")).toBeInTheDocument();
    expect(within(screen.getByTestId("chat-transcript")).getAllByText("hi")).toHaveLength(1);
  });
});

describe("send: the first status", () => {
  // The two cadences themselves run on useChatSession.test's fake clock; this is the page asking for both.
  it("A send is read by quick polls that wait for nothing until its status shows, then by reads that wait for the turn's end", async () => {
    const user = userEvent.setup();
    const loaded = wireSession({ messages: [wire.agent("hello")] });
    const chat = steeredChat(loaded);
    server.use(...chat.handlers);
    const waits: (string | null)[] = [];
    server.use(http.get(api(`/api/sessions/${SESSION_ID}/task`), ({ request }) => {
      waits.push(new URL(request.url).searchParams.get("wait_ms"));
    }));

    renderChatPage(<PostDetailPage />);
    await waitFor(() => expect(screen.getByText("hello")).toBeInTheDocument());
    waits.length = 0;

    await send(user, "hi");
    await waitFor(() => expect(waits.length).toBeGreaterThanOrEqual(2));
    expect(new Set(waits)).toEqual(new Set([null]));

    chat.now(wireSession({ messages: [wire.agent("hello"), wire.user("hi"), wire.tool("intent_router")] }), "processing");
    expect(await screen.findByText("Thinking...")).toBeInTheDocument();
    await waitFor(() => expect(waits.at(-1)).toBe("2000"));
  });
});

/**
 * F1 — what the composer's config actually puts on the wire.
 *
 * The composer is synced from the session on load, so it — not the request the
 * user last made — is the config for the next turn. The page used to translate
 * every empty value into `undefined`, which JSON drops and the backend reads as
 * "unchanged": the drawer's Clear buttons removed the pill and nothing else.
 */
describe("send: config on the wire", () => {
  async function sendAndReadBody(session: ReturnType<typeof wireSession>) {
    const user = userEvent.setup();
    const routes = sessionHandlers({ session, task: wireTask("none") });
    server.use(...routes.handlers, sendHandler("t1", session));
    const requests = captureRequests();

    renderChatPage(<PostDetailPage />);
    await waitFor(() => expect(screen.getByPlaceholderText(/Ask to refine/i)).toBeInTheDocument());
    await send(user, "hi");

    await waitFor(async () =>
      expect(await requests.count(`/api/sessions/${SESSION_ID}/messages`)).toBe(1),
    );
    const [post] = await requests.matching(`/api/sessions/${SESSION_ID}/messages`);
    return post.jsonBody as Record<string, unknown>;
  }

  it("F1: a session with no config sends explicit clears, not omitted keys", async () => {
    const body = await sendAndReadBody(wireSession({ messages: [wire.agent("hello")] }));

    expect(body.post_type).toBeNull();
    expect(body.char_limit).toBeNull();
    expect(body.languages).toEqual([]);
    expect(body).toHaveProperty("social_connection_id", null);
  });

  it("F1: a session that carries config sends it back untouched", async () => {
    // The composer keeps only an account the user owns: conn-x is theirs.
    server.use(...connectorHandlers([makeConnector({ id: "conn-x", platform: "x" })]));
    const body = await sendAndReadBody(
      wireSession({
        messages: [wire.agent("hello")],
        post_type: { slug: "thread", name: "Thread" },
        char_limit: 280,
        languages: [{ slug: "uk", name: "Ukrainian" }],
        social_connection_id: "conn-x",
      }),
    );

    expect(body.post_type).toEqual({ slug: "thread", name: "Thread" });
    expect(body.char_limit).toBe(280);
    expect(body.languages).toEqual([{ slug: "uk", name: "Ukrainian" }]);
    expect(body.social_connection_id).toBe("conn-x");
  });

  it("a session holding a retired format shows Auto and sends none", async () => {
    const body = await sendAndReadBody(
      wireSession({ messages: [wire.agent("hello")], post_type: { slug: "hot_take", name: "Hot Take" } }),
    );

    expect(screen.getByTestId("composer-format-pill")).toHaveAccessibleName(/^Post settings: Post format: Auto · /);
    expect(body).toHaveProperty("post_type", null);
  });
});

describe("reconnect after a refresh", () => {
  it("A task that already failed appends one error bubble and does not poll", async () => {
    const routes = sessionHandlers({
      session: wireSession({ messages: [wire.user("earlier")] }),
      task: wireTask("failed", { task_id: "t9", error: "x" }),
    });
    server.use(...routes.handlers);

    renderChatPage(<PostDetailPage />);

    await waitFor(() => expect(screen.getByText("x")).toBeInTheDocument());
    expect(screen.getAllByText("x")).toHaveLength(1);
    expect(capture("chat_task_failed")[0]?.[0]).toMatchObject({ source: "reconnect" });

    // A failed reconnect must NOT start the poll loop.
    const after = routes.calls.task;
    await idle();
    expect(routes.calls.task).toBe(after);
  });
});

describe("pending message handed over from the home page", () => {
  it("The handover key is consumed and sent exactly once", async () => {
    sessionStorage.setItem(`pending_message_${SESSION_ID}`, "make a post");
    const loaded = wireSession({ messages: [] });
    const done = wireSession({ messages: [wire.user("make a post"), wire.agent("ok")] });
    const routes = sessionHandlers({
      session: [loaded, done, done],
      task: [wireTask("processing"), wireTask("completed")],
    });
    const requests = captureRequests();
    server.use(...routes.handlers, sendHandler("t1", loaded));

    renderChatPage(<PostDetailPage />);
    // The /studio start's loader line carries on here, so the handoff reads as
    // one loader; a chat with no first turn keeps "Loading session...".
    expect(screen.getByText("Starting a new chat…")).toBeInTheDocument();
    expect(screen.queryByText("Loading session...")).not.toBeInTheDocument();

    await waitFor(() => expect(screen.getByText("ok")).toBeInTheDocument());
    expect(sessionStorage.getItem(`pending_message_${SESSION_ID}`)).toBeNull();
    expect(await requests.count("/messages")).toBe(1);
    expect(capture("chat_message_sent")[0]?.[0]).toMatchObject({ is_initial_message: true });
  });

  it("A second mount finds the consumed key and bills exactly one agent run", async () => {
    sessionStorage.setItem(`pending_message_${SESSION_ID}`, "make a post");
    const loaded = wireSession({ messages: [] });
    const done = wireSession({ messages: [wire.user("make a post"), wire.agent("ok")] });
    const routes = sessionHandlers({
      session: [loaded, done, done, done],
      task: [wireTask("processing"), wireTask("completed"), wireTask("none")],
    });
    const requests = captureRequests();
    server.use(...routes.handlers, sendHandler("t1", loaded));

    // StrictMode's dev double-mount is a no-op in this harness, so exercise the
    // real dedup the page relies on: the handover key is REMOVED synchronously
    // before the send. A genuine second mount (dev remount / fast refresh /
    // route re-entry) must therefore find nothing to send.
    const view = renderChatPage(
      <StrictMode>
        <PostDetailPage />
      </StrictMode>,
    );
    await waitFor(async () => expect(await requests.count("/messages")).toBe(1));
    expect(sessionStorage.getItem(`pending_message_${SESSION_ID}`)).toBeNull();

    view.unmount();
    renderChatPage(<PostDetailPage />);
    await waitFor(() => expect(screen.getByText("ok")).toBeInTheDocument());
    // Still one send total — the remount did not re-bill.
    expect(await requests.count("/messages")).toBe(1);
  });
});

describe("lifecycle", () => {
  it("Unmounting mid-poll clears the interval", async () => {
    const running = wireSession({ messages: [wire.user("earlier")] });
    const routes = sessionHandlers({
      session: running,
      task: wireTask("processing", { task_id: "t9" }),
    });
    server.use(...routes.handlers);

    const view = renderChatPage(<PostDetailPage />);
    await waitFor(() => expect(routes.calls.task).toBeGreaterThan(0));

    view.unmount();
    // A read already on its way may still arrive; a surviving loop would go on reading.
    const after = routes.calls.task;
    await idle();
    expect(routes.calls.task).toBeLessThanOrEqual(after + 1);
  });

  it("A finished publish batch refetches the session", async () => {
    const first = wireSession({ messages: [wire.agent("before")] });
    const second = wireSession({ messages: [wire.agent("before"), wire.agent("after publish")] });
    const routes = sessionHandlers({ session: [first, second], task: wireTask("none") });
    server.use(...routes.handlers);

    renderChatPage(<PostDetailPage />);
    await waitFor(() => expect(screen.getByText("before")).toBeInTheDocument());

    const { PUBLISH_BATCH_FINISHED_EVENT } = await import("@/components/PublishTaskProvider");
    window.dispatchEvent(new Event(PUBLISH_BATCH_FINISHED_EVENT));

    await waitFor(() => expect(screen.getByText("after publish")).toBeInTheDocument());
  });

  it("The sidebar's processing registry is entered on send and left on completion", async () => {
    const user = userEvent.setup();
    const loaded = wireSession({ messages: [] });
    const done = wireSession({ messages: [wire.user("hi"), wire.agent("ok")] });
    const routes = sessionHandlers({
      session: [loaded, loaded, done],
      task: [wireTask("none"), wireTask("processing"), wireTask("completed")],
    });
    server.use(...routes.handlers, sendHandler("t1", loaded));

    renderChatPage(<PostDetailPage />);
    await waitFor(() => expect(screen.getByPlaceholderText(/Ask to refine/i)).toBeInTheDocument());

    await send(user, "hi");
    await waitFor(() => expect(processing.add).toHaveBeenCalledWith(SESSION_ID));
    // The effect's else-branch also calls removeProcessingSession(sessionId) at
    // mount, so "left on completion" can't be a bare toHaveBeenCalledWith — it
    // would be green from mount alone.
    //
    // Order, not a snapshotted count: a fast turn may already have left when the add is seen.
    const lastCallOrder = (mock: typeof processing.add) => {
      const orders = mock.mock.invocationCallOrder.filter(
        (_, i) => mock.mock.calls[i][0] === SESSION_ID,
      );
      return orders.length ? Math.max(...orders) : -1;
    };

    await waitFor(() => expect(screen.getByText("ok")).toBeInTheDocument());
    await waitFor(() => expect(lastCallOrder(processing.remove)).toBeGreaterThan(lastCallOrder(processing.add)));
  });
});

/** A window of this width: `matchMedia` answers min-width queries the way the browser would. */
function atWidth(px: number) {
  vi.spyOn(window, "matchMedia").mockImplementation(((q: string) => {
    const m = /min-width:\s*([\d.]+)(px|rem)/.exec(q);
    const min = m ? Number(m[1]) * (m[2] === "rem" ? 16 : 1) : Infinity;
    return {
      matches: px >= min, media: q, onchange: null,
      addListener() {}, removeListener() {},
      addEventListener() {}, removeEventListener() {}, dispatchEvent: () => false,
    };
  }) as never);
}

/** A send whose run writes one post with `tool`; it runs until the test calls `finish`. */
function wireWriterRun(tool = "create_post") {
  const loaded = wireSession({ messages: [wire.agent("hi")] });
  const done = wireSession({
    messages: [wire.agent("hi"), wire.user("go"), wire.tool(tool)],
    posts: [wirePost("p1", { post: "Generated body" })],
  });
  const chat = steeredChat(loaded);
  server.use(...chat.handlers);
  const finish = async () => {
    // Read running at least once after the send: a turn over before that never opens anything.
    await waitFor(() => expect(chat.calls.task).toBeGreaterThan(1));
    chat.now(done, "completed");
  };
  return { finish };
}

describe("posts panel auto-open", () => {
  afterEach(() => vi.restoreAllMocks());

  it("Below 1440px a finished writer run opens the posts sheet, which never takes the composer — text typed during the turn goes out on Enter", async () => {
    atWidth(1280);
    const user = userEvent.setup();
    const run = wireWriterRun();
    const requests = captureRequests();

    renderChatPage(<PostDetailPage />);
    await waitFor(() => expect(screen.getByText("hi")).toBeInTheDocument());
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await send(user, "go");
    const box = screen.getByPlaceholderText(/Ask to refine/i);
    await user.paste("typed meanwhile");
    await run.finish();

    const sheet = await screen.findByRole("dialog");
    await waitFor(() => expect(within(sheet).getByText("Generated body")).toBeInTheDocument());
    // The docked column stays shut: it is not on screen at this width.
    expect(screen.getByRole("button", { name: /Show posts panel/i, hidden: true })).toBeInTheDocument();
    // A peek: the focus stays in the composer and the chat stays reachable.
    expect(document.activeElement).toBe(box);
    expect(box).toHaveValue("typed meanwhile");

    await user.keyboard("{Enter}");
    await waitFor(async () => expect(await requests.matching(/\/messages$/)).toHaveLength(2));
    const [, second] = await requests.matching(/\/messages$/);
    expect(second.jsonBody).toMatchObject({ message: "typed meanwhile" });
    // The reply goes to the chat behind it: the peek closes.
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("A click on the composer after the turn end lands there — the next message is typed and sent", async () => {
    atWidth(1280);
    const user = userEvent.setup();
    const run = wireWriterRun();
    const requests = captureRequests();

    renderChatPage(<PostDetailPage />);
    await waitFor(() => expect(screen.getByText("hi")).toBeInTheDocument());
    await send(user, "go");
    const box = screen.getByPlaceholderText(/Ask to refine/i);
    box.blur();
    await run.finish();

    const sheet = await screen.findByRole("dialog");
    await waitFor(() => expect(within(sheet).getByText("Generated body")).toBeInTheDocument());
    expect(document.activeElement).toBe(document.body);

    await user.click(box);
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(document.activeElement).toBe(box);
    await user.keyboard("next one{Enter}");
    await waitFor(async () => expect(await requests.matching(/\/messages$/)).toHaveLength(2));
    const [, second] = await requests.matching(/\/messages$/);
    expect(second.jsonBody).toMatchObject({ message: "next one" });
  });

  it("The peek closed by its X gives the focus back to the composer", async () => {
    atWidth(1280);
    const user = userEvent.setup();
    const run = wireWriterRun();

    renderChatPage(<PostDetailPage />);
    await waitFor(() => expect(screen.getByText("hi")).toBeInTheDocument());
    await send(user, "go");
    const box = screen.getByPlaceholderText(/Ask to refine/i);
    await run.finish();

    const sheet = await screen.findByRole("dialog");
    await user.click(within(sheet).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await waitFor(() => expect(document.activeElement).toBe(box));
  });

  it("On a phone the full-screen peek takes the focus from the hidden composer; its X gives it back, text kept", async () => {
    atWidth(390);
    const user = userEvent.setup();
    const run = wireWriterRun();

    renderChatPage(<PostDetailPage />);
    await waitFor(() => expect(screen.getByText("hi")).toBeInTheDocument());
    await send(user, "go");
    const box = screen.getByPlaceholderText(/Ask to refine/i);
    await user.paste("half a thought");
    await run.finish();

    const sheet = await screen.findByRole("dialog");
    await waitFor(() => expect(sheet.contains(document.activeElement)).toBe(true));
    await user.click(within(sheet).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await waitFor(() => expect(document.activeElement).toBe(box));
    expect(box).toHaveValue("half a thought");
  });

  it("The sheet opened by a click is still modal and takes the focus", async () => {
    atWidth(1280);
    const user = userEvent.setup();
    const routes = sessionHandlers({
      session: [wireSession({ messages: [wire.agent("earlier")], posts: [wirePost("p1", { post: "Old body" })] })],
      task: [wireTask("none")],
    });
    server.use(...routes.handlers);

    renderChatPage(<PostDetailPage />);
    await waitFor(() => expect(screen.getByText("earlier")).toBeInTheDocument());
    await user.click(screen.getByRole("button", { name: /Posts \(1\)/ }));
    const sheet = await screen.findByRole("dialog");
    await waitFor(() => expect(sheet.contains(document.activeElement)).toBe(true));
    // Modal: the page behind it is out of the a11y tree.
    expect(screen.queryByPlaceholderText(/Ask to refine/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Posts \(1\)/ })).not.toBeInTheDocument();
  });

  it("A turn end that shows the one-time connect prompt opens the sheet only once the prompt closes", async () => {
    atWidth(1280);
    const user = userEvent.setup();
    const run = wireWriterRun();
    server.use(http.patch(api("/api/auth/onboarding/flag/:flag"), () => HttpResponse.json({ message: "ok" })));

    renderChatPage(<PostDetailPage />, {
      user: makeUser({ has_connectors: false, onboarding_checklist: { sessions_created: 3 } as never }),
    });
    await waitFor(() => expect(screen.getByText("hi")).toBeInTheDocument());
    await send(user, "go");
    await run.finish();

    // Only the prompt: the posts sheet does not stack under it.
    const prompt = await screen.findByRole("dialog", { name: /Connect a channel to publish from the chat/i });
    await new Promise((r) => setTimeout(r, 300));
    expect(screen.getAllByRole("dialog")).toHaveLength(1);

    await user.click(within(prompt).getByRole("button", { name: /Close/i }));
    const sheet = await screen.findByRole("dialog");
    await waitFor(() => expect(within(sheet).getByText("Generated body")).toBeInTheDocument());
  });

  it("The one-time connect prompt waits while the user is typing their next message, which stays theirs", async () => {
    atWidth(1280);
    const user = userEvent.setup();
    const run = wireWriterRun();
    const flags: string[] = [];
    server.use(http.patch(api("/api/auth/onboarding/flag/:flag"), ({ params }) => {
      flags.push(String(params.flag));
      return HttpResponse.json({ message: "ok" });
    }));

    renderChatPage(<PostDetailPage />, {
      user: makeUser({ has_connectors: false, onboarding_checklist: { sessions_created: 3 } as never }),
    });
    await waitFor(() => expect(screen.getByText("hi")).toBeInTheDocument());
    await send(user, "go");
    const box = screen.getByPlaceholderText(/Ask to refine/i);
    await user.type(box, "next idea");
    await run.finish();

    // The turn ends (its post is on the board): no prompt over the words, and it is still unseen.
    await waitFor(() => expect(screen.getAllByText("Generated body").length).toBeGreaterThan(0));
    await new Promise((r) => setTimeout(r, 300));
    expect(screen.queryByRole("dialog", { name: /Connect a channel to publish from the chat/i })).toBeNull();
    expect(flags).not.toContain("connect_modal_shown");
    expect(box).toHaveValue("next idea");
    expect(box).toHaveFocus();
  });

  it("The first turn handed over from /studio opens the sheet when it ends", async () => {
    atWidth(1280);
    sessionStorage.setItem(`pending_message_${SESSION_ID}`, "make a post");
    const loaded = wireSession({ messages: [] });
    const done = wireSession({
      messages: [wire.user("make a post"), wire.tool("create_post")],
      posts: [wirePost("p1", { post: "First body" })],
    });
    const routes = sessionHandlers({
      session: [loaded, done, done],
      task: [wireTask("processing"), wireTask("completed")],
    });
    // A real send takes a network round trip; without one MSW settles the whole
    // turn inside one render batch and the page never sees it running.
    server.use(...routes.handlers, sendResolver(async () => {
      await new Promise((r) => setTimeout(r, 50));
      return HttpResponse.json({ task_id: "t1", session: loaded });
    }));

    renderChatPage(<PostDetailPage />);
    const sheet = await screen.findByRole("dialog");
    await waitFor(() => expect(within(sheet).getByText("First body")).toBeInTheDocument());
  });

  it("Reopening a chat that already has posts opens neither the sheet nor the column", async () => {
    atWidth(1440);
    const routes = sessionHandlers({
      session: [wireSession({
        messages: [wire.agent("earlier"), wire.tool("create_post")],
        posts: [wirePost("p1", { post: "Old body" })],
      })],
      task: [wireTask("none")],
    });
    server.use(...routes.handlers);

    renderChatPage(<PostDetailPage />);
    await waitFor(() => expect(screen.getByText("earlier")).toBeInTheDocument());
    await new Promise((r) => setTimeout(r, 300));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("From 1440px a finished run that used a writer tool opens the docked panel (was 2xl)", async () => {
    atWidth(1440);
    const user = userEvent.setup();
    const run = wireWriterRun();

    renderChatPage(<PostDetailPage />);
    await waitFor(() => expect(screen.getByText("hi")).toBeInTheDocument());
    await send(user, "go");
    await run.finish();

    await waitFor(() => expect(screen.getByText("Generated body")).toBeInTheDocument());
    expect(
      screen.getByRole("button", { name: /Hide posts panel/i }),
    ).toBeInTheDocument();
  });

  it("At 1440px with the Chats rail pinned (a ~1075px row) the turn end peeks the sheet, never squeezes the chat", async () => {
    atWidth(1440);
    const rect = Element.prototype.getBoundingClientRect;
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
      return this.hasAttribute("data-studio-split") ? ({ width: 1075 } as DOMRect) : rect.call(this);
    });
    const user = userEvent.setup();
    const run = wireWriterRun();

    renderChatPage(<PostDetailPage />);
    await waitFor(() => expect(screen.getByText("hi")).toBeInTheDocument());
    await send(user, "go");
    await run.finish();

    const sheet = await screen.findByRole("dialog");
    await waitFor(() => expect(within(sheet).getByText("Generated body")).toBeInTheDocument());
    expect(screen.getByRole("button", { name: /Show posts panel/i, hidden: true })).toBeInTheDocument();
  });

  it("A run that only searched the web leaves the panel closed", async () => {
    const user = userEvent.setup();
    const run = wireWriterRun("web_search");

    renderChatPage(<PostDetailPage />);
    await waitFor(() => expect(screen.getByText("hi")).toBeInTheDocument());
    await send(user, "go");
    await run.finish();

    // The finished run's chip says it searched (no running label left over).
    await waitFor(() => expect(screen.getByText("Searched the web")).toBeInTheDocument());
    await waitFor(() => expect(screen.getByRole("button", { name: /Show posts panel/i })).toBeInTheDocument());
    const panelToggle = screen.getByRole("button", { name: /Show posts panel/i });
    expect(within(panelToggle).getByText("1")).toBeInTheDocument();
  });
});
