/**
 * The stop flow of the chat hook shared by the Studio and the
 * Account Assistant: a Stop pressed before the send returned its task is honoured,
 * a stopped turn stays open until the backend has written its closing line (the
 * user's message and "Run cancelled." show live, no reload), and a failed run
 * whose rescue already closed the turn shows that one line, not a second error.
 */
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AuthContext } from "@/contexts/AuthContext";
import { ProcessingSessionProvider } from "@/contexts/ProcessingSessionContext";
import { cancelTask, getSession, getTaskStatus, sendMessage, type TaskStatus } from "@/services/sessions";
import { ApiError } from "@/services/api";
import { makeUser } from "@/test/factories/user";
import { IntlWrapper } from "@/test/render";
import { makeAuthValue } from "@/test/render/providers";
import type { SessionDetail } from "@/types/session";

import { ChatTurnBusy } from "@/components/chat/chatSendError";

import { useChatSession } from "./useChatSession";

vi.mock("@/services/sessions", () => ({
  getSession: vi.fn(),
  getTaskStatus: vi.fn(),
  sendMessage: vi.fn(),
  cancelTask: vi.fn(),
}));

const SID = "s-hook"; // its own: the tabs of other test files share this process's BroadcastChannel

function session(messages: SessionDetail["messages"]): SessionDetail {
  return { id: SID, surface: "assistant", messages, posts: [], unsentMessage: null } as unknown as SessionDetail;
}

type Message = SessionDetail["messages"][number];
const user = (content: string) =>
  ({ id: `u-${content}`, type: "user", content, timestamp: "2026-10-29T10:00:00Z" }) as Message;
const agent = (content: string) =>
  ({ id: `a-${content}`, type: "agent", content, timestamp: "2026-10-29T10:00:01Z" }) as Message;

function status(over: Partial<TaskStatus>): TaskStatus {
  return { status: "none", taskId: null, error: null, rescuePending: false, rescued: false, ...over };
}

function wrapper({ children }: { children: ReactNode }) {
  return (
    <AuthContext.Provider value={makeAuthValue({ user: makeUser() })}>
      <ProcessingSessionProvider>
        <IntlWrapper>{children}</IntlWrapper>
      </ProcessingSessionProvider>
    </AuthContext.Provider>
  );
}

/** From here time moves only by `advance` (`waitFor` cannot be used: it waits on the same clock). */
function fakeClock() {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date"] });
}
const advance = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });

async function mount() {
  const hook = renderHook(() => useChatSession(SID, { expectedSurface: "assistant" }), { wrapper });
  await waitFor(() => expect(hook.result.current.isLoading).toBe(false));
  return hook;
}

beforeEach(() => {
  vi.mocked(getSession).mockReset().mockResolvedValue(session([]));
  vi.mocked(getTaskStatus).mockReset().mockResolvedValue(status({}));
  vi.mocked(sendMessage).mockReset();
  vi.mocked(cancelTask).mockReset().mockResolvedValue({ status: "cancelled" } as never);
});

afterEach(() => { vi.useRealTimers(); });

describe("useChatSession — stop", () => {
  it("honours a Stop pressed before the send returned its task", async () => {
    const { result } = await mount();
    let resolveSend!: (v: { taskId: string; session: null }) => void;
    vi.mocked(sendMessage).mockReturnValue(new Promise(r => { resolveSend = r; }) as never);
    vi.mocked(getTaskStatus).mockResolvedValue(status({ status: "processing", taskId: "t-1" }));

    let sent!: Promise<void>;
    act(() => { sent = result.current.send({ message: "tea", model: null }); });
    await waitFor(() => expect(result.current.isProcessing).toBe(true));
    await act(async () => { await result.current.stop(); });
    expect(cancelTask).not.toHaveBeenCalled(); // no task id yet

    await act(async () => { resolveSend({ taskId: "t-1", session: null }); await sent; });
    await waitFor(() => expect(cancelTask).toHaveBeenCalledWith(SID));
  });

  it("keeps the stopped turn open until its closing line is written, then shows it without a reload", async () => {
    const { result } = await mount();
    fakeClock();
    vi.mocked(sendMessage).mockResolvedValue({ taskId: "t-1", session: null } as never);
    vi.mocked(getTaskStatus).mockResolvedValue(status({ status: "processing", taskId: "t-1" }));
    await act(async () => { await result.current.send({ message: "tea", model: null }); });
    expect(result.current.activeTaskId).toBe("t-1");

    // Stopped: the task is gone, but the rescue is still writing the turn.
    vi.mocked(getTaskStatus).mockResolvedValue(status({ rescuePending: true }));
    await act(async () => { await result.current.stop(); });
    await advance(2000);
    expect(result.current.isProcessing).toBe(true);

    // Written: the poll reads the transcript once more and the turn ends.
    vi.mocked(getTaskStatus).mockResolvedValue(status({}));
    vi.mocked(getSession).mockResolvedValue(session([user("tea"), agent("Run cancelled.")]) as never);
    await advance(2000);
    expect(result.current.isProcessing).toBe(false);
    expect(result.current.session?.messages.map(m => m.content)).toEqual(["tea", "Run cancelled."]);
    expect(result.current.pendingMessage).toBeNull();
  });

  it("shows a failed run's own closing line once, never a second error beside it", async () => {
    const { result } = await mount();
    vi.mocked(sendMessage).mockResolvedValue({ taskId: "t-1", session: null } as never);
    vi.mocked(getTaskStatus).mockResolvedValue(status({
      status: "failed", taskId: "t-1", error: "The AI service is not available right now.", rescued: true,
    }));
    vi.mocked(getSession).mockResolvedValue(
      session([user("tea"), agent("The AI service is not available right now. Please try again later.")]) as never,
    );

    await act(async () => { await result.current.send({ message: "tea", model: null }); });
    await waitFor(() => expect(result.current.isProcessing).toBe(false));
    expect(result.current.session?.messages.map(m => m.type)).toEqual(["user", "agent"]);
  });

  it("reconnects to a turn whose closing line is still being written", async () => {
    fakeClock();
    vi.mocked(getTaskStatus).mockResolvedValue(status({ rescuePending: true }));
    const { result } = renderHook(() => useChatSession(SID, { expectedSurface: "assistant" }), { wrapper });
    await advance(0);
    expect(result.current.isProcessing).toBe(true);

    vi.mocked(getTaskStatus).mockResolvedValue(status({}));
    vi.mocked(getSession).mockResolvedValue(session([user("tea"), agent("Run cancelled.")]) as never);
    await advance(2000);
    expect(result.current.isProcessing).toBe(false);
    expect(result.current.session?.messages).toHaveLength(2);
  });
});

describe("useChatSession — a \"Not sent.\" message another turn takes the place of", () => {
  async function mountFailed(first: Parameters<ReturnType<typeof useChatSession>["send"]>[0]) {
    const onFailedDisplaced = vi.fn();
    const hook = renderHook(() => useChatSession(SID, { expectedSurface: "assistant", onFailedDisplaced }), { wrapper });
    await waitFor(() => expect(hook.result.current.isLoading).toBe(false));
    vi.mocked(sendMessage).mockRejectedValueOnce(new Error("offline")).mockResolvedValue({ taskId: "t-1", session: null } as never);
    await act(async () => { await hook.result.current.send(first).catch(() => {}); });
    expect(hook.result.current.pendingMessage).toMatchObject({ content: first.message, failed: true });
    vi.mocked(getTaskStatus).mockResolvedValue(status({ status: "processing", taskId: "t-1" }));
    return { ...hook, onFailedDisplaced };
  }
  const photo = { id: "ph1", url: "https://cdn.test/ph1.jpg" };

  it("hands its words and photos back once, whoever sends the next turn", async () => {
    const { result, onFailedDisplaced } = await mountFailed({ message: "my long words", model: null, photos: [photo] });
    await act(async () => { await result.current.send({ message: "Archive", model: null, button: true }); });
    expect(onFailedDisplaced).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ content: "my long words", photos: [photo] }));
    expect(result.current.pendingMessage).toMatchObject({ content: "Archive" });
  });

  it("hands nothing back on its own Try again", async () => {
    const { result, onFailedDisplaced } = await mountFailed({ message: "my long words", model: null });
    act(() => result.current.retry());
    await waitFor(() => expect(sendMessage).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(result.current.pendingMessage).toMatchObject({ content: "my long words" }));
    expect(result.current.pendingMessage?.failed).toBeFalsy();
    expect(onFailedDisplaced).not.toHaveBeenCalled();
  });

  it("hands nothing back of a button's turn: its words were never typed", async () => {
    const { result, onFailedDisplaced } = await mountFailed({ message: "Archive", model: null, button: true });
    await act(async () => { await result.current.send({ message: "and this", model: null }); });
    expect(onFailedDisplaced).not.toHaveBeenCalled();
  });

  /** Another tab's turn, followed here to its end over the transcript `messages`. */
  async function followOtherTabsTurn(result: { current: ReturnType<typeof useChatSession> }, messages: SessionDetail["messages"]) {
    fakeClock();
    act(() => { document.dispatchEvent(new Event("visibilitychange")); });
    await advance(0);
    expect(result.current.activeTaskId).toBe("t-1");
    vi.mocked(getTaskStatus).mockResolvedValue(status({}));
    vi.mocked(getSession).mockResolvedValue(session(messages) as never);
    await advance(2000);
    expect(result.current.isProcessing).toBe(false);
    expect(result.current.session?.messages).toHaveLength(messages.length);
  }

  it("stays when another tab's turn runs and ends here, and is still handed back after it", async () => {
    const { result, onFailedDisplaced } = await mountFailed({ message: "my long words", model: null });
    await followOtherTabsTurn(result, [user("from the other tab"), agent("done")]);
    expect(result.current.pendingMessage).toMatchObject({ content: "my long words", failed: true });

    await act(async () => { await result.current.send({ message: "next", model: null }); });
    expect(onFailedDisplaced).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ content: "my long words" }));
  });

  it("goes when that turn was its own after all: the transcript has it", async () => {
    const { result } = await mountFailed({ message: "my long words", model: null });
    const { clientTurnId } = result.current.pendingMessage!;
    expect(clientTurnId).toBeTruthy();
    await followOtherTabsTurn(result, [{ ...user("my long words"), clientTurnId }, agent("done")]);
    expect(result.current.pendingMessage).toBeNull();
  });

  it("a turn refused as busy displaces nothing", async () => {
    const { result, onFailedDisplaced } = await mountFailed({ message: "my long words", model: null });
    vi.mocked(sendMessage).mockReturnValue(new Promise(() => {}) as never);
    act(() => { void result.current.send({ message: "second", model: null }).catch(() => {}); });
    expect(onFailedDisplaced).toHaveBeenCalledOnce();
    // A third while the second is out changes no bubble and hands nothing back.
    await act(async () => { await expect(result.current.send({ message: "third", model: null })).rejects.toBeInstanceOf(ChatTurnBusy); });
    expect(onFailedDisplaced).toHaveBeenCalledOnce();
    expect(result.current.pendingMessage).toMatchObject({ content: "second" });
  });
});

describe("useChatSession — a send right after a Stop", () => {
  const refused = (code: string) => new ApiError(409, "x", { body: { detail: "x", code } });

  it("sends again once the stopped run has closed, instead of failing on chat_generating", async () => {
    const { result } = await mount();
    vi.mocked(sendMessage)
      .mockRejectedValueOnce(refused("chat_generating"))
      .mockResolvedValueOnce({ taskId: "t-2", session: null } as never);
    vi.mocked(getTaskStatus).mockResolvedValue(status({ status: "processing", taskId: "t-2" }));

    fakeClock();
    act(() => { void result.current.send({ message: "again", model: null }); });
    await advance(999);
    expect(sendMessage).toHaveBeenCalledTimes(1);
    await advance(1);
    expect(sendMessage).toHaveBeenCalledTimes(2);
    expect(result.current.activeTaskId).toBe("t-2");
    expect(result.current.pendingMessage?.content).toBe("again");
  });

  it("gives up on a chat still busy after the third try, 3 s in", async () => {
    const { result } = await mount();
    vi.mocked(sendMessage).mockRejectedValue(refused("chat_generating"));

    fakeClock();
    let thrown: unknown;
    act(() => { void result.current.send({ message: "again", model: null }).catch(e => { thrown = e; }); });
    await advance(2999);
    expect(sendMessage).toHaveBeenCalledTimes(2);
    expect(thrown).toBeUndefined();
    await advance(1);
    expect((thrown as ApiError).code).toBe("chat_generating");
    await advance(60_000);
    expect(sendMessage).toHaveBeenCalledTimes(3);
    expect(result.current.isProcessing).toBe(false);
  });

  it("the sent bubble shows the pictures of the elements it names", async () => {
    const { result } = await mount();
    vi.mocked(sendMessage).mockResolvedValueOnce({ taskId: "t-3", session: null } as never);
    vi.mocked(getTaskStatus).mockResolvedValue(status({ status: "processing", taskId: "t-3" }));
    const item = {
      id: "b1", slug: "logo", name: "Logo", category: "brand" as const, text: "", order: 0, lastUsedAt: null, createdAt: "", updatedAt: "", voice: null, locations: [], props: [], characters: [],
      images: [{ assetId: "a1", url: "https://cdn.test/a1.png", width: 1, height: 1, altText: null, available: true }],
    };
    await act(async () => { await result.current.send({ message: "with @logo", model: null, elementItems: [item] }); });
    expect(result.current.pendingMessage?.elementPhotos).toEqual([
      { id: "a1", url: "https://cdn.test/a1.png", element: { slug: "logo", name: "Logo" }, preview: true },
    ]);
    expect(result.current.pendingMessage?.photos).toBeUndefined();
  });

  it("never resends a refusal that is not chat_generating", async () => {
    const { result } = await mount();
    vi.mocked(sendMessage).mockRejectedValue(refused("chat_limit_reached"));

    let thrown: unknown;
    await act(async () => { await result.current.send({ message: "again", model: null }).catch(e => { thrown = e; }); });
    expect(sendMessage).toHaveBeenCalledTimes(1);
    expect((thrown as ApiError).code).toBe("chat_limit_reached");
    expect(result.current.isProcessing).toBe(false);
  });

  it("sends a message typed while the stopped turn is still closing, once it has closed", async () => {
    const { result } = await mount();
    vi.mocked(sendMessage).mockResolvedValueOnce({ taskId: "t-1", session: null } as never);
    vi.mocked(getTaskStatus).mockResolvedValue(status({ status: "processing", taskId: "t-1" }));
    fakeClock();
    await act(async () => { await result.current.send({ message: "tea", model: null }); });
    expect(result.current.activeTaskId).toBe("t-1");

    vi.mocked(getTaskStatus).mockResolvedValue(status({ rescuePending: true }));
    await act(async () => { await result.current.stop(); });

    vi.mocked(sendMessage).mockResolvedValueOnce({ taskId: "t-2", session: null } as never);
    let next!: Promise<void>;
    act(() => { next = result.current.send({ message: "coffee", model: null }); });
    expect(sendMessage).toHaveBeenCalledTimes(1); // waits for the close

    // The stopped turn closes; only then does "coffee" go out.
    vi.mocked(getTaskStatus).mockResolvedValue(status({}));
    await advance(2000);
    await next;
    expect(sendMessage).toHaveBeenCalledTimes(2);
    expect(vi.mocked(sendMessage).mock.calls[1][1]).toMatchObject({ message: "coffee" });
  });

  it("refuses out loud a send during a running turn, so the composer keeps the text", async () => {
    const { result } = await mount();
    vi.mocked(sendMessage).mockResolvedValueOnce({ taskId: "t-1", session: null } as never);
    vi.mocked(getTaskStatus).mockResolvedValue(status({ status: "processing", taskId: "t-1" }));
    await act(async () => { await result.current.send({ message: "tea", model: null }); });
    await waitFor(() => expect(result.current.activeTaskId).toBe("t-1"));

    await expect(result.current.send({ message: "coffee", model: null })).rejects.toBeInstanceOf(ChatTurnBusy);
    expect(sendMessage).toHaveBeenCalledTimes(1);
  });
});

describe("useChatSession — the first status after a send", () => {
  const routerChip = () =>
    ({ id: "tc-1", type: "tool_call", content: "intent_router", toolName: "intent_router", timestamp: "2026-10-29T10:00:01Z" }) as Message;

  async function sendAndPoll(fastFirstStatus: boolean) {
    const hook = renderHook(
      () => useChatSession(SID, { expectedSurface: "assistant", fastFirstStatus }),
      { wrapper },
    );
    await waitFor(() => expect(hook.result.current.isLoading).toBe(false));
    fakeClock();
    vi.mocked(getTaskStatus).mockReset().mockResolvedValue(status({ status: "processing", taskId: "t-1" }));
    vi.mocked(getSession).mockResolvedValue(session([user("tea")]) as never);
    vi.mocked(sendMessage).mockResolvedValue({ taskId: "t-1", session: null } as never);
    await act(async () => { await hook.result.current.send({ message: "tea", model: null }); });
    return hook;
  }
  const polls = () => vi.mocked(getTaskStatus).mock.calls.length;

  it("shows a status written 0.5 s after dispatch without waiting the 2 s poll, then polls every 2 s", async () => {
    const { result, unmount } = await sendAndPoll(true);
    expect(polls()).toBe(1); // the immediate poll: nothing yet

    // The worker writes "Analyzing request..." ~0.3 s after dispatch: the next
    // fast poll (0.4 s) shows it — at the old cadence it waited for 2 s.
    await advance(300);
    vi.mocked(getSession).mockResolvedValue(session([user("tea"), routerChip()]) as never);
    await advance(100);
    expect(polls()).toBe(2);
    expect(result.current.session?.messages.map(m => m.type)).toEqual(["user", "tool_call"]);

    // First activity seen: back to the steady cadence, 2 s from that poll.
    await advance(1999);
    expect(polls()).toBe(2);
    await advance(1);
    expect(polls()).toBe(3);
    await advance(2000);
    expect(polls()).toBe(4);
    unmount();
  });

  it("returns to the 2 s cadence after the fast window when the turn shows nothing", async () => {
    const { unmount } = await sendAndPoll(true);
    // Fast polls at 0, 0.4 … 4.8 s and the one at 5.2 s that finds the window over.
    await advance(5200);
    expect(polls()).toBe(14);
    await advance(1999);
    expect(polls()).toBe(14);
    await advance(1);
    expect(polls()).toBe(15);
    unmount();
  });

  it("never starts a fast poll before the previous one has returned", async () => {
    const { unmount } = await sendAndPoll(true);
    let release!: () => void;
    vi.mocked(getTaskStatus).mockReturnValueOnce(
      new Promise(r => { release = () => r(status({ status: "processing", taskId: "t-1" })); }) as never,
    );
    await advance(400);
    expect(polls()).toBe(2); // this one hangs
    await advance(1200);
    expect(polls()).toBe(2);
    release();
    await advance(400);
    expect(polls()).toBe(3);
    unmount();
  });

  it("reads a turn whose fast poll stalled at once when the steady cadence takes over", async () => {
    const { unmount } = await sendAndPoll(true);
    vi.mocked(getTaskStatus).mockReturnValueOnce(new Promise(() => {}) as never); // never returns
    await advance(400);
    expect(polls()).toBe(2);
    await advance(6599); // 6.999 s
    expect(polls()).toBe(2);
    await advance(1); // 7 s: the steady cadence starts with a poll of its own
    expect(polls()).toBe(3);
    await advance(2000);
    expect(polls()).toBe(4);
    unmount();
  });

  it("never lets a poll held past the turn's end overwrite the closed turn", async () => {
    const { result, unmount } = await sendAndPoll(false);
    // The 2 s poll reads the transcript at once but its /task answer is held.
    let release!: () => void;
    vi.mocked(getTaskStatus).mockReturnValueOnce(
      new Promise(r => { release = () => r(status({ status: "completed", taskId: "t-1" })); }) as never,
    );
    await advance(2000);
    expect(polls()).toBe(2);

    // The 4 s poll ends the turn with its reply.
    vi.mocked(getTaskStatus).mockResolvedValue(status({ status: "completed", taskId: "t-1" }));
    vi.mocked(getSession).mockResolvedValue(session([user("tea"), agent("Here.")]) as never);
    await advance(2000);
    expect(result.current.isProcessing).toBe(false);
    expect(result.current.session?.messages.map(m => m.content)).toEqual(["tea", "Here."]);

    // The held poll returns with the 2 s transcript: dropped.
    await act(async () => { release(); await vi.advanceTimersByTimeAsync(0); });
    expect(result.current.session?.messages.map(m => m.content)).toEqual(["tea", "Here."]);
    unmount();
  });

  it("keeps the 2 s cadence for a host that did not opt in (Account Assistant)", async () => {
    const { unmount } = await sendAndPoll(false);
    expect(polls()).toBe(1);
    vi.mocked(getSession).mockResolvedValue(session([user("tea"), routerChip()]) as never);
    await advance(1999);
    expect(polls()).toBe(1);
    await advance(1);
    expect(polls()).toBe(2);
    await advance(2000);
    expect(polls()).toBe(3);
    unmount();
  });

  it("ends the turn from a fast poll and polls no more", async () => {
    const { result, unmount } = await sendAndPoll(true);
    vi.mocked(getTaskStatus).mockResolvedValue(status({ status: "completed", taskId: "t-1" }));
    vi.mocked(getSession).mockResolvedValue(session([user("tea"), agent("Here.")]) as never);
    await advance(400);
    expect(result.current.isProcessing).toBe(false);
    const ended = polls();
    await advance(10_000);
    expect(polls()).toBe(ended);
    unmount();
  });

  // A fast Queue turn: the transcript read beside the "completed" status predates the
  // turn's last write (its receipt), so the turn's end reads it once more after the status.
  it("ends a fast turn from a transcript read after the status, never the stale one beside it", async () => {
    const { result, unmount } = await sendAndPoll(true);
    const receipt = { ...agent("Queued."), cards: [{ kind: "receipt" }] } as unknown as Message;
    vi.mocked(getTaskStatus).mockResolvedValue(status({ status: "completed", taskId: "t-1" }));
    vi.mocked(getSession)
      .mockResolvedValueOnce(session([user("tea"), agent("Queued.")]) as never)
      .mockResolvedValue(session([user("tea"), receipt]) as never);
    await advance(400);
    expect(result.current.isProcessing).toBe(false);
    expect(result.current.session?.messages.at(-1)?.cards).toEqual([{ kind: "receipt" }]);
    unmount();
  });
});

describe("useChatSession — the Studio's turn end without the 2 s wait", () => {
  const statusCalls = () => vi.mocked(getTaskStatus).mock.calls;
  const sessionReads = () => vi.mocked(getSession).mock.calls.length;
  /** A status the server holds until the test answers it. */
  function heldStatus() {
    let answer!: (s: TaskStatus) => void;
    vi.mocked(getTaskStatus).mockReturnValueOnce(new Promise(r => { answer = r; }) as never);
    return (s: Partial<TaskStatus>) => act(async () => { answer(status(s)); await vi.advanceTimersByTimeAsync(0); });
  }

  async function sendWaiting() {
    const hook = renderHook(
      () => useChatSession(SID, { expectedSurface: "posts", waitForTurnEnd: true }),
      { wrapper },
    );
    await waitFor(() => expect(hook.result.current.isLoading).toBe(false));
    fakeClock();
    vi.mocked(getTaskStatus).mockReset().mockResolvedValue(status({ status: "processing", taskId: "t-1" }));
    vi.mocked(getSession).mockReset().mockResolvedValue(session([user("tea")]) as never);
    vi.mocked(sendMessage).mockResolvedValue({ taskId: "t-1", session: null } as never);
    return hook;
  }
  async function send(hook: Awaited<ReturnType<typeof sendWaiting>>) {
    await act(async () => { await hook.result.current.send({ message: "tea", model: null }); });
  }

  it("asks the status to wait, shows the transcript read beside it at once, and starts no cycle sooner than 2 s", async () => {
    const hook = await sendWaiting();
    const answer = heldStatus();
    await send(hook);
    expect(statusCalls()).toEqual([[SID, 2000]]);
    // The transcript read beside the held status is on screen before the status answers.
    expect(hook.result.current.session?.messages.map(m => m.content)).toEqual(["tea"]);
    expect(hook.result.current.pendingMessage).toBeNull();

    // The server answers "still running" after 0.5 s: the next cycle waits out the 2 s.
    await advance(500);
    await answer({ status: "processing", taskId: "t-1" });
    await advance(1499);
    expect(statusCalls()).toHaveLength(1);
    await advance(1);
    expect(statusCalls()).toHaveLength(2);
    hook.unmount();
  });

  it("never overlaps two cycles: the next starts only after the held status returns", async () => {
    const hook = await sendWaiting();
    const answer = heldStatus();
    await send(hook);
    await advance(5000);
    expect(statusCalls()).toHaveLength(1);
    await answer({ status: "processing", taskId: "t-1" });
    expect(statusCalls()).toHaveLength(2); // 5 s since it began: at once
    hook.unmount();
  });

  it("ends the turn the moment the status says so, from a transcript read after it", async () => {
    const hook = await sendWaiting();
    const answer = heldStatus();
    await send(hook);
    const readsBefore = sessionReads();
    // The worker finishes 0.7 s into the wait: the status answers then, and the
    // transcript read beside it (from before the end) is read once more.
    vi.mocked(getSession).mockResolvedValue(session([user("tea"), agent("Here.")]) as never);
    await advance(700);
    await answer({ status: "none" });
    expect(hook.result.current.isProcessing).toBe(false);
    expect(sessionReads()).toBe(readsBefore + 1);
    expect(hook.result.current.session?.messages.map(m => m.content)).toEqual(["tea", "Here."]);
    await advance(10_000);
    expect(statusCalls()).toHaveLength(1);
    hook.unmount();
  });

  it("reads right after the cycle in flight when Stop is pressed, never beside it", async () => {
    const hook = await sendWaiting();
    const answer = heldStatus();
    await send(hook);
    vi.mocked(getTaskStatus).mockResolvedValue(status({ rescuePending: true }));
    await act(async () => { await hook.result.current.stop(); });
    expect(cancelTask).toHaveBeenCalledWith(SID);
    expect(statusCalls()).toHaveLength(1); // the held one is still in flight

    await answer({ rescuePending: true });
    expect(statusCalls()).toHaveLength(2); // at once, not 2 s later
    expect(hook.result.current.isProcessing).toBe(true);

    vi.mocked(getTaskStatus).mockResolvedValue(status({}));
    vi.mocked(getSession).mockResolvedValue(session([user("tea"), agent("Run cancelled.")]) as never);
    await advance(2000);
    expect(hook.result.current.isProcessing).toBe(false);
    expect(hook.result.current.session?.messages.map(m => m.content)).toEqual(["tea", "Run cancelled."]);
    hook.unmount();
  });

  it("shows a Stop's closing line from the status that held through the rescue, with no cycle after it", async () => {
    const hook = await sendWaiting();
    const answer = heldStatus();
    await send(hook);
    await act(async () => { await hook.result.current.stop(); });
    const readsBefore = sessionReads();

    // The server holds the status through the rescue and answers once its hold is
    // released: the transcript read right after it carries the closing line.
    vi.mocked(getSession).mockResolvedValue(session([user("tea"), agent("Run cancelled.")]) as never);
    await advance(600);
    await answer({ status: "none", rescued: true });
    expect(hook.result.current.isProcessing).toBe(false);
    expect(hook.result.current.session?.messages.map(m => m.content)).toEqual(["tea", "Run cancelled."]);
    expect(sessionReads()).toBe(readsBefore + 1);
    await advance(10_000);
    expect(statusCalls()).toHaveLength(1);
    hook.unmount();
  });

  it("takes over from a status that never returns", async () => {
    const hook = await sendWaiting();
    heldStatus(); // never answered
    await send(hook);
    await advance(9999);
    expect(statusCalls()).toHaveLength(1);
    await advance(1);
    expect(statusCalls()).toHaveLength(2);
    hook.unmount();
  });
});

describe("useChatSession — an image still drawing after its turn", () => {
  const imageReply = (status: "running" | "succeeded" | "failed") => ({
    ...agent(`image-${status}`),
    cards: [{ kind: "image", generation: { id: "g1", status, errorCode: null, creditsCharged: 0, imageUrl: null } }],
  }) as unknown as Message;
  const reads = () => vi.mocked(getSession).mock.calls.length;

  /** The chat as loaded, read under fake timers (a page that comes back to a stopped turn). */
  async function mountWith(messages: Message[]) {
    const hook = await mount();
    fakeClock();
    vi.mocked(getSession).mockResolvedValue(session(messages));
    await act(async () => { await hook.result.current.refresh(); });
    return hook;
  }

  it("re-reads the chat every 4 s while a card draws with no turn running, and stops once it is made", async () => {
    const { result, unmount } = await mountWith([user("a lighthouse"), imageReply("running")]);
    const before = reads();
    await advance(3999);
    expect(reads()).toBe(before);
    await advance(1);
    expect(reads()).toBe(before + 1);

    vi.mocked(getSession).mockResolvedValue(session([user("a lighthouse"), imageReply("succeeded")]));
    await advance(4000);
    expect(result.current.session?.messages[1].cards?.[0].generation?.status).toBe("succeeded");
    const done = reads();
    await advance(20000);
    expect(reads()).toBe(done);
    unmount();
  });

  it("reads nothing more when no card draws", async () => {
    const { unmount } = await mountWith([user("a lighthouse"), imageReply("failed")]);
    const before = reads();
    await advance(20000);
    expect(reads()).toBe(before);
    unmount();
  });

  it("gives up after its window: a card the backend never closes is not read forever", async () => {
    const { unmount } = await mountWith([user("a lighthouse"), imageReply("running")]);
    const before = reads();
    await advance(6 * 60 * 1000 + 8000);
    const atEnd = reads();
    expect(atEnd - before).toBeGreaterThanOrEqual(89);
    await advance(60000);
    expect(reads()).toBe(atEnd);
    unmount();
  });
});
