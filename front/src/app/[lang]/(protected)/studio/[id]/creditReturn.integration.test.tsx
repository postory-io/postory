/**
 * Buy credits from a chat brings the user back to that chat.
 *
 * The chat's buttons pass the chat's own path, so checkout returns to the chat
 * with its unsent message, and the page confirms the paid session on return.
 */
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { setRouteParams } from "@/test/setup";
import { CREDITS_SPENT_EVENT } from "@/services/usage";

import { PostDetailPage } from "./page";
import { SESSION_ID, renderChatPage, sendHandler, sessionHandlers, wireSession, wireTask, type WireSession } from "./chatTestKit";

const { openBuyCredits } = vi.hoisted(() => ({ openBuyCredits: vi.fn() }));
// Stable, as the provider's is: a fresh fn per render re-runs the return handshake.
vi.mock("@/components/billing/BillingLimitProvider", async () =>
  (await import("@/test/fakes/billing")).billingProviderMock(() => ({ openBuyCredits })));

vi.mock("@/hooks/chat/waitingPoll", async (real) => (await import("./quickWaitingPoll")).quickWaitingPoll(await real()));

vi.mock("@/contexts/ProcessingSessionContext", () => ({
  useProcessingSession: () => ({
    processingSessionIds: new Set<string>(),
    addProcessingSession: vi.fn(),
    removeProcessingSession: vi.fn(),
    setProcessingSessions: vi.fn(),
  }),
  ProcessingSessionProvider: ({ children }: { children: React.ReactNode }) => children,
}));

/** A chat whose first message the credit gate refused (the session read's own fields). */
function refusedChat(): WireSession {
  return { ...wireSession(), unsent_message: "Write a post about tea", unsent_reason: "plan_limit" } as WireSession;
}

beforeEach(() => {
  setRouteParams({ id: SESSION_ID });
  openBuyCredits.mockReset();
  server.use(...sessionHandlers({ session: refusedChat(), task: wireTask("none") }).handlers);
});

afterEach(() => {
  window.history.replaceState(null, "", "/");
});


// Round 3: a source shared from Chrome with a refused first message was
// nowhere on the page, and its resend went out without it.
describe("A refused first message that shared a source", () => {
  it("shows the source under the words, and in the composer once they are put back", async () => {
    const source = { kind: "selection", url: "https://en.wikipedia.org/wiki/Tea", title: "Tea", text: "Tea is a drink." };
    server.use(...sessionHandlers({
      session: { ...refusedChat(), unsent_capture: source } as WireSession, task: wireTask("none"),
    }).handlers);
    renderChatPage(<PostDetailPage />);

    const notice = await screen.findByTestId("chat-unsent-message");
    expect(notice).toHaveTextContent("Tea is a drink.");
    expect(notice).toHaveTextContent("from en.wikipedia.org");
    expect(screen.queryByTestId("start-capture-source")).not.toBeInTheDocument();

    await userEvent.click(screen.getByTestId("chat-unsent-use-message"));
    const composed = await screen.findByTestId("start-capture-source");
    expect(composed).toHaveTextContent("Tea is a drink.");
    // The server holds it for the first send: nothing to remove here.
    expect(screen.queryByTestId("start-capture-remove")).not.toBeInTheDocument();

    // The send's session read has the turn reading it: the waiting bubble keeps the source.
    const running = sessionHandlers({ session: wireSession(), task: wireTask("processing", { task_id: "task-1" }) });
    server.use(sendHandler("task-1", wireSession()), ...running.handlers);
    await userEvent.click(screen.getByTestId("chat-send"));
    // A second read: the first was shown.
    await waitFor(() => expect(running.calls.session).toBeGreaterThan(1));
    const bubble = await screen.findByTestId("shared-source-quote");
    expect(bubble).toHaveTextContent("Tea is a drink.");
    expect(screen.queryByTestId("start-capture-source")).not.toBeInTheDocument();
  });
});
