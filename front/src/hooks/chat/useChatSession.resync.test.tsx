/**
 * One chat open in two tabs: a tab that comes back re-reads the chat
 * (and follows a run still going), a turn one tab ends makes the other re-read it, and
 * a message the server refuses for its length leaves no Retry bubble to loop on.
 */
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AuthContext } from "@/contexts/AuthContext";
import { ProcessingSessionProvider } from "@/contexts/ProcessingSessionContext";
import { getSession, getTaskStatus, sendMessage, type TaskStatus } from "@/services/sessions";
import { ApiError } from "@/services/api";
import { makeUser } from "@/test/factories/user";
import { IntlWrapper } from "@/test/render";
import { makeAuthValue } from "@/test/render/providers";
import type { SessionDetail } from "@/types/session";

import { CHAT_TURN_CHANNEL } from "./useChatResync";
import { useChatSession } from "./useChatSession";

vi.mock("@/services/sessions", () => ({
  getSession: vi.fn(),
  getTaskStatus: vi.fn(),
  sendMessage: vi.fn(),
  cancelTask: vi.fn(),
}));

const SID = "s-resync"; // its own: the tabs of other test files share this process's BroadcastChannel
type Message = SessionDetail["messages"][number];
const user = (content: string) =>
  ({ id: `u-${content}`, type: "user", content, timestamp: "2026-11-20T10:00:00Z" }) as Message;
const agent = (content: string) =>
  ({ id: `a-${content}`, type: "agent", content, timestamp: "2026-11-20T10:00:01Z" }) as Message;
const session = (messages: Message[]) =>
  ({ id: SID, surface: "assistant", messages, posts: [], unsentMessage: null }) as unknown as SessionDetail;
const status = (over: Partial<TaskStatus>): TaskStatus =>
  ({ status: "none", taskId: null, error: null, rescuePending: false, rescued: false, ...over });

function wrapper({ children }: { children: ReactNode }) {
  return (
    <AuthContext.Provider value={makeAuthValue({ user: makeUser() })}>
      <ProcessingSessionProvider>
        <IntlWrapper>{children}</IntlWrapper>
      </ProcessingSessionProvider>
    </AuthContext.Provider>
  );
}

async function mount() {
  const hook = renderHook(() => useChatSession(SID, { expectedSurface: "assistant" }), { wrapper });
  await waitFor(() => expect(hook.result.current.isLoading).toBe(false));
  // The reconnect read on load has settled (its gate holds re-reads until then).
  await waitFor(() => expect(getTaskStatus).toHaveBeenCalled());
  return hook;
}

function comeBack() {
  act(() => { document.dispatchEvent(new Event("visibilitychange")); });
}

const contents = (s: SessionDetail | null) => s?.messages.map(m => m.content);

beforeEach(() => {
  vi.mocked(getSession).mockReset().mockResolvedValue(session([user("tea"), agent("Post 1")]));
  vi.mocked(getTaskStatus).mockReset().mockResolvedValue(status({}));
  vi.mocked(sendMessage).mockReset();
});

/** From here time moves only by `advance` (`waitFor` cannot be used: it waits on the same clock). */
function fakeClock() {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date"] });
}
const advance = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
afterEach(() => { vi.useRealTimers(); });

describe("useChatSession — another tab changed the chat", () => {
  it("re-reads the chat when the tab comes back into view", async () => {
    const { result } = await mount();
    expect(contents(result.current.session)).toEqual(["tea", "Post 1"]);

    vi.mocked(getSession).mockResolvedValue(session([user("tea"), agent("Post 1"), user("shorter"), agent("Post 1, shorter")]));
    comeBack();
    await waitFor(() => expect(contents(result.current.session)).toEqual(["tea", "Post 1", "shorter", "Post 1, shorter"]));
    expect(result.current.isProcessing).toBe(false);
  });

  it("follows a run another tab started, live, until it ends", async () => {
    const { result } = await mount();
    fakeClock();

    vi.mocked(getTaskStatus).mockResolvedValue(status({ status: "processing", taskId: "t-9" }));
    vi.mocked(getSession).mockResolvedValue(session([user("tea"), agent("Post 1"), user("shorter")]));
    comeBack();
    await advance(0);
    expect(result.current.activeTaskId).toBe("t-9");
    expect(result.current.isProcessing).toBe(true);

    vi.mocked(getTaskStatus).mockResolvedValue(status({ status: "completed" }));
    vi.mocked(getSession).mockResolvedValue(session([user("tea"), agent("Post 1"), user("shorter"), agent("Post 1, shorter")]));
    await advance(2000);
    expect(result.current.isProcessing).toBe(false);
    expect(contents(result.current.session)).toEqual(["tea", "Post 1", "shorter", "Post 1, shorter"]);
  });

  it("reads once for the visibilitychange and focus pair of one return", async () => {
    await mount();
    const before = vi.mocked(getSession).mock.calls.length;
    comeBack();
    act(() => { window.dispatchEvent(new Event("focus")); });
    await waitFor(() => expect(vi.mocked(getSession).mock.calls.length).toBe(before + 1));
  });

  it("re-reads an idle tab when another tab's turn on this chat ends, with no focus change", async () => {
    const tabB = await mount();
    const tabA = await mount();

    vi.mocked(sendMessage).mockResolvedValue({ taskId: "t-1", session: null } as never);
    vi.mocked(getTaskStatus).mockResolvedValue(status({ status: "processing", taskId: "t-1" }));
    fakeClock();
    await act(async () => { await tabA.result.current.send({ message: "shorter", model: null }); });
    expect(tabA.result.current.activeTaskId).toBe("t-1");

    vi.mocked(getTaskStatus).mockResolvedValue(status({ status: "completed" }));
    vi.mocked(getSession).mockResolvedValue(session([user("tea"), agent("Post 1"), user("shorter"), agent("Post 1, shorter")]));
    await advance(2000);
    expect(tabA.result.current.isProcessing).toBe(false);
    vi.useRealTimers(); // the other tab hears it over a real channel
    await waitFor(() => expect(contents(tabB.result.current.session)).toEqual(["tea", "Post 1", "shorter", "Post 1, shorter"]));
    expect(tabB.result.current.isProcessing).toBe(false);
  });

  it("leaves this chat alone when another tab's turn is on another chat", async () => {
    await mount();
    const before = vi.mocked(getSession).mock.calls.length;
    const heard = new BroadcastChannel(CHAT_TURN_CHANNEL);
    const otherTab = new BroadcastChannel(CHAT_TURN_CHANNEL);
    const delivered = new Promise((resolve) => { heard.onmessage = resolve; });
    otherTab.postMessage({ sessionId: "another-chat", turn: "ended" });
    await act(async () => { await delivered; });
    heard.close();
    otherTab.close();
    expect(vi.mocked(getSession).mock.calls.length).toBe(before);
  });
});

describe("useChatSession — a message refused for its length", () => {
  it("drops the pending bubble (no Retry loop) and hands the refusal to the composer", async () => {
    const { result } = await mount();
    const tooLong = new ApiError(422, "String should have at most 50000 characters", {
      body: { detail: [{ type: "string_too_long", loc: ["body", "message"], msg: "String should have at most 50000 characters", ctx: { max_length: 50000 } }] },
    });
    vi.mocked(sendMessage).mockRejectedValue(tooLong);

    let thrown: unknown;
    await act(async () => { await result.current.send({ message: "x".repeat(10), model: null }).catch(e => { thrown = e; }); });
    expect(thrown).toBe(tooLong);
    expect(result.current.pendingMessage).toBeNull();
    expect(result.current.isProcessing).toBe(false);
  });
});
