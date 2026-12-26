/**
 * One chat edit of a post with its own versions, replayed as the server sends it — while the turn runs
 * each session GET lays the staged shared text over the board (`sessions/state.py`, the in-progress updates) with
 * the old versions; the re-adapted versions land with the turn's one write, read once its task is over. The card
 * names only the account whose version the turn left as it was, and nothing while it runs.
 */
import { expect, it, vi, beforeEach } from "vitest";
import { screen, userEvent, waitFor } from "@/test/render";
import { server } from "@/test/msw/server";
import { setRouteParams } from "@/test/setup";
import { makeConnector } from "@/test/factories/connectors";
import { connectorHandlers } from "@/test/msw/handlers/account";
import { scheduledPostHandlers } from "@/test/msw/handlers/scheduledPosts";
import { PostDetailPage } from "./page";
import {
  SESSION_ID, renderChatPage, sendMessageAs, steeredChat, wire, wirePost, wireSession, type WireSession,
} from "./chatTestKit";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());
vi.mock("@/hooks/chat/waitingPoll", async (real) => (await import("./quickWaitingPoll")).quickWaitingPoll(await real()));
beforeEach(() => setRouteParams({ id: SESSION_ID }));

const li = makeConnector({ platform: "linkedin", platform_username: "li" });
const x = makeConnector({ platform: "x", platform_username: "me" });
const th = makeConnector({ platform: "threads", platform_username: "th" });

const ASK = wire.user("replace intentionally with deliberately");
const board = (shared: string, ownX: string[], said: string | null): WireSession => wireSession({
  social_connection_id: li.id,
  messages: said === null ? [] : [ASK, ...(said ? [wire.agent(said)] : [])],
  posts: [wirePost("p1", {
    post: shared, social_connection_id: li.id,
    per_connection_settings: {
      [x.id]: { target: true, parts_override: ownX },
      [th.id]: { target: true, parts_override: ["My own Threads words."] },
    },
  })],
});

it("judges a chat edit as its turn ends: the re-adapted version says nothing, the one left does", async () => {
  const before = board("An intentionally slow step.", ["An intentionally", "slow step."], null);
  const running = board("A deliberately slow step.", ["An intentionally", "slow step."], "");
  const after = board("A deliberately slow step.", ["A deliberately", "slow step."], "Updated post 1.");
  const chat = steeredChat(before);
  server.use(...scheduledPostHandlers({ rows: [] }), ...chat.handlers, ...connectorHandlers([li, x, th]));
  renderChatPage(<PostDetailPage />);
  const user = userEvent.setup();
  await screen.findAllByRole("tab", { name: /@me version/ });
  const line = () => screen.queryAllByTestId("session-post-version-stale-all").map((el) => el.textContent);
  expect(line()).toEqual([]);

  await sendMessageAs(user, ASK.content);
  chat.now(running, "processing");
  await waitFor(() => expect(screen.getAllByDisplayValue("A deliberately slow step.").length).toBeGreaterThan(0));
  // The running turn's text, the versions still the old ones.
  expect(line()).toEqual([]);

  chat.now(after, "completed");
  expect(await screen.findByText("Updated post 1.")).toBeInTheDocument();
  await waitFor(() => expect(line()[0]).toMatch(/^@th keeps its own text, so this change isn't there\./));
});
