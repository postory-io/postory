/** The initial transcript is independent of task discovery; neither may dispatch twice. */
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ChatTurnBusy } from "@/components/chat/chatSendError";
import { AuthContext } from "@/contexts/AuthContext";
import { ProcessingSessionProvider } from "@/contexts/ProcessingSessionContext";
import { cancelTask, getSession, getTaskStatus, sendMessage, type TaskStatus } from "@/services/sessions";
import { ApiError } from "@/services/api";
import { notifyCreditsSpent } from "@/services/usage";
import { makeUser } from "@/test/factories/user";
import { IntlWrapper } from "@/test/render";
import { makeAuthValue } from "@/test/render/providers";
import { deferred, deferredQueue } from "@/test/support/deferred";
import { mockRouter } from "@/test/setup";
import type { SessionDetail } from "@/types/session";

import { setPendingTurn } from "./pendingTurn";
import { useChatSession } from "./useChatSession";

vi.mock("@/services/sessions", () => ({
  getSession: vi.fn(), getTaskStatus: vi.fn(), sendMessage: vi.fn(), cancelTask: vi.fn(),
}));
vi.mock("@/services/usage", () => ({ notifyCreditsSpent: vi.fn() }));

const SID = "load-1";
const message = { type: "agent" as const, content: "Stored answer", timestamp: "2026-10-30T08:00:00Z" };

function detail(overrides: Partial<SessionDetail> = {}): SessionDetail {
  return {
    id: SID, createdAt: "2026-10-30T08:00:00Z", surface: "assistant", messages: [message],
    latestPost: null, posts: [], archivedPosts: [], selectedPostId: null, parsedContent: null,
    webSearchResult: null, webSearchSources: null, kbSources: null, mode: null, postType: null,
    model: null, charLimit: null, languages: null, socialConnectionId: null,
    socialConnectionPlatform: null, socialConnectionUsername: null, socialConnectionAvatarUrl: null,
    isOwner: true, ownerName: null, ownerAvatarUrl: null, unsentMessage: null, studioSource: null,
    ...overrides,
  };
}

function task(overrides: Partial<TaskStatus> = {}): TaskStatus {
  return { status: "none", taskId: null, error: null, rescuePending: false, rescued: false, ...overrides };
}

function Wrapper({ children }: { children: ReactNode }) {
  return (
    <AuthContext.Provider value={makeAuthValue({ user: makeUser() })}>
      <ProcessingSessionProvider><IntlWrapper>{children}</IntlWrapper></ProcessingSessionProvider>
    </AuthContext.Provider>
  );
}

beforeEach(() => {
  vi.mocked(getSession).mockReset().mockResolvedValue(detail());
  vi.mocked(getTaskStatus).mockReset().mockResolvedValue(task());
  vi.mocked(sendMessage).mockReset().mockResolvedValue({ taskId: "t1", session: detail() });
  vi.mocked(cancelTask).mockReset().mockResolvedValue({ status: "cancelled" });
  vi.mocked(notifyCreditsSpent).mockClear();
  mockRouter.replace.mockClear();
});

describe("initial chat load", () => {
  it("starts detail and task together, paints history before slow status, and gates sends until discovery settles", async () => {
    const sessionRead = deferred<SessionDetail>();
    const statusRead = deferred<TaskStatus>();
    vi.mocked(getSession).mockReturnValue(sessionRead.promise);
    vi.mocked(getTaskStatus).mockReturnValue(statusRead.promise);
    const { result } = renderHook(() => useChatSession(SID, { expectedSurface: "assistant" }), { wrapper: Wrapper });

    expect(getSession).toHaveBeenCalledTimes(1);
    expect(getTaskStatus).toHaveBeenCalledTimes(1);
    await act(async () => { sessionRead.resolve(detail()); });
    expect(result.current.isLoading).toBe(false);
    expect(result.current.session?.messages).toEqual([message]);
    expect(result.current.isProcessing).toBe(false);
    await expect(result.current.send({ message: "next", model: null })).rejects.toBeInstanceOf(ChatTurnBusy);
    expect(sendMessage).not.toHaveBeenCalled();
    expect(notifyCreditsSpent).not.toHaveBeenCalled();

    await act(async () => { statusRead.resolve(task()); });
    await act(async () => { await result.current.send({ message: "next", model: null }); });
    expect(sendMessage).toHaveBeenCalledTimes(1);
    expect(vi.mocked(sendMessage).mock.calls[0]).toEqual([SID, { message: "next", intent: undefined, clientTurnId: expect.any(String) }]);
    expect(result.current.session?.messages).toEqual([message]);
  });

  // Another user's chat is the owner's to poll — its task read 404s for an admin.

  it("handles an early task rejection and releases the send gate after detail loads", async () => {
    const sessionRead = deferred<SessionDetail>();
    const statusRead = deferred<TaskStatus>();
    vi.mocked(getSession).mockReturnValue(sessionRead.promise);
    vi.mocked(getTaskStatus).mockReturnValue(statusRead.promise);
    const { result } = renderHook(() => useChatSession(SID, { expectedSurface: "assistant" }), { wrapper: Wrapper });

    await act(async () => { statusRead.reject(new ApiError(503, "unavailable")); });
    expect(result.current.isLoading).toBe(true);
    await act(async () => { sessionRead.resolve(detail()); });
    expect(result.current.isLoading).toBe(false);
    expect(result.current.error).toBeNull();
    await act(async () => { await result.current.send({ message: "next", model: null }); });
    expect(sendMessage).toHaveBeenCalledTimes(1);
  });

  it("does not reread or consume a pending turn until the authoritative surface is validated", async () => {
    setPendingTurn(SID, "draft the letter");
    vi.mocked(getSession).mockResolvedValue(detail({ surface: "posts" }));
    const { result } = renderHook(() => useChatSession(SID, { expectedSurface: "assistant" }), { wrapper: Wrapper });

    await waitFor(() => expect(mockRouter.replace).toHaveBeenCalledWith(`/studio/${SID}`));
    expect(result.current.session).toBeNull();
    expect(sessionStorage.getItem(`pending_message_${SID}`)).toBe("draft the letter");
    expect(sendMessage).not.toHaveBeenCalled();
    expect(getTaskStatus).not.toHaveBeenCalled();
  });

  it("colours the handed-over turn's slugs at once, and again on its Try again; they never go to the server", async () => {
    setPendingTurn(SID, "/hook-first about @brand-name", [], undefined, undefined, { skills: ["hook-first"], elements: ["brand-name"] });
    vi.mocked(sendMessage).mockRejectedValueOnce(new Error("boom"));
    const { result } = renderHook(() => useChatSession(SID, { expectedSurface: "assistant" }), { wrapper: Wrapper });

    await waitFor(() => expect(result.current.pendingMessage?.failed).toBe(true));
    const coloured = { skillSlugs: new Set(["hook-first"]), elementSlugs: new Set(["brand-name"]) };
    expect(result.current.pendingMessage).toMatchObject(coloured);
    const post = deferred<Awaited<ReturnType<typeof sendMessage>>>();
    vi.mocked(sendMessage).mockReturnValue(post.promise);
    act(() => result.current.retry());
    expect(result.current.pendingMessage).toMatchObject(coloured);
    for (const [, request] of vi.mocked(sendMessage).mock.calls) expect(request).not.toHaveProperty("slugs");
    await act(async () => { post.resolve({ taskId: "t1", session: detail() }); });
  });

  it("hands an explicit image turn to the server and retains it for retry", async () => {
    const image = { prompt: "a lime", model: "codex-subscription-image", aspect: "1:1", references: [],
      target: { kind: "chat" as const }, idempotencyKey: "image-key", source: "result_regenerate" as const };
    setPendingTurn(SID, "Regenerate photo 1", [], undefined, undefined, undefined, image);
    vi.mocked(sendMessage).mockRejectedValueOnce(new Error("network"));
    const { result } = renderHook(() => useChatSession(SID, { expectedSurface: "assistant" }), { wrapper: Wrapper });
    await waitFor(() => expect(result.current.pendingMessage?.failed).toBe(true));
    expect(vi.mocked(sendMessage).mock.calls[0][1]).toMatchObject({ intent: "generate_image", image });
    act(() => result.current.retry());
    await waitFor(() => expect(sendMessage).toHaveBeenCalledTimes(2));
    expect(vi.mocked(sendMessage).mock.calls[1][1]).toMatchObject({ intent: "generate_image", image });
  });

  it("hands over a new turn once and without a speculative pre-dispatch task read", async () => {
    setPendingTurn(SID, "draft the letter");
    const post = deferred<Awaited<ReturnType<typeof sendMessage>>>();
    vi.mocked(sendMessage).mockReturnValue(post.promise);
    const { result } = renderHook(() => useChatSession(SID, { expectedSurface: "assistant" }), { wrapper: Wrapper });

    await waitFor(() => expect(sendMessage).toHaveBeenCalledTimes(1));
    expect(vi.mocked(sendMessage).mock.calls[0]).toEqual([SID, { message: "draft the letter", clientTurnId: expect.any(String) }]);
    expect(sessionStorage.getItem(`pending_message_${SID}`)).toBeNull();
    expect(getTaskStatus).not.toHaveBeenCalled();
    expect(result.current.pendingMessage?.content).toBe("draft the letter");
    await act(async () => { post.resolve({ taskId: "t1", session: detail() }); });
    expect(sendMessage).toHaveBeenCalledTimes(1);
  });

  it("keeps a removed session out of the chat even if its speculative status also fails", async () => {
    vi.mocked(getSession).mockRejectedValue(new ApiError(404, "gone"));
    vi.mocked(getTaskStatus).mockRejectedValue(new ApiError(404, "gone"));
    const { result } = renderHook(() => useChatSession(SID, { expectedSurface: "assistant" }), { wrapper: Wrapper });

    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.notFound).toBe(true);
    expect(result.current.error).toBeNull();
    expect(result.current.session).toBeNull();
    expect(sendMessage).not.toHaveBeenCalled();
  });

  it("rereads a rescued terminal transcript after status so its closing line is shown once", async () => {
    const staleRead = deferred<SessionDetail>();
    const statusRead = deferred<TaskStatus>();
    const closed = detail({ messages: [message, { ...message, content: "Run cancelled." }] });
    vi.mocked(getSession).mockReturnValueOnce(staleRead.promise).mockResolvedValue(closed);
    vi.mocked(getTaskStatus).mockReturnValue(statusRead.promise);
    const { result } = renderHook(() => useChatSession(SID, { expectedSurface: "assistant" }), { wrapper: Wrapper });

    await act(async () => { staleRead.resolve(detail()); });
    expect(result.current.session?.messages).toEqual([message]);
    await act(async () => { statusRead.resolve(task({ status: "failed", taskId: "t1", rescued: true, error: "cancelled" })); });
    await waitFor(() => expect(getSession).toHaveBeenCalledTimes(2));
    expect(result.current.session?.messages.map(m => m.content)).toEqual(["Stored answer", "Run cancelled."]);
    expect(result.current.isProcessing).toBe(false);
    expect(sendMessage).not.toHaveBeenCalled();
  });

  it("does not let the old session's status unlock a newer session's admission gate", async () => {
    const reads = deferredQueue<TaskStatus>();
    vi.mocked(getSession).mockImplementation(async id => detail({ id }));
    vi.mocked(getTaskStatus).mockImplementation(() => reads.next());
    const { result, rerender } = renderHook(
      ({ id }) => useChatSession(id, { expectedSurface: "assistant" }),
      { wrapper: Wrapper, initialProps: { id: SID } },
    );
    await waitFor(() => expect(result.current.session?.id).toBe(SID));
    rerender({ id: "load-2" });
    await waitFor(() => expect(result.current.session?.id).toBe("load-2"));

    await act(async () => { reads.at(0).resolve(task()); });
    await expect(result.current.send({ message: "next", model: null })).rejects.toBeInstanceOf(ChatTurnBusy);
    expect(sendMessage).not.toHaveBeenCalled();
    await act(async () => { reads.at(1).resolve(task()); });
    await act(async () => { await result.current.send({ message: "next", model: null }); });
    expect(sendMessage).toHaveBeenCalledWith("load-2", expect.objectContaining({ message: "next" }));
    expect(sendMessage).toHaveBeenCalledTimes(1);
  });

  it("ignores a late processing status after unmount instead of starting orphan polls", async () => {
    const statusRead = deferred<TaskStatus>();
    vi.mocked(getTaskStatus).mockReturnValue(statusRead.promise);
    const { result, unmount } = renderHook(() => useChatSession(SID, { expectedSurface: "assistant" }), { wrapper: Wrapper });
    await waitFor(() => expect(result.current.session).not.toBeNull());
    unmount();
    await act(async () => { statusRead.resolve(task({ status: "processing", taskId: "t1" })); });
    expect(getSession).toHaveBeenCalledTimes(1);
    expect(getTaskStatus).toHaveBeenCalledTimes(1);
  });

  it("a StrictMode cleanup cannot release the live effect's gate", async () => {
    const statuses = deferredQueue<TaskStatus>();
    vi.mocked(getTaskStatus).mockImplementation(() => statuses.next());
    // React 19 replays effects only with StrictMode at the ROOT; a nested
    // wrapper does not exercise the setup -> cleanup -> setup sequence.
    const { result } = renderHook(() => useChatSession(SID, { expectedSurface: "assistant" }), {
      wrapper: Wrapper, reactStrictMode: true,
    });
    await waitFor(() => expect(result.current.session).not.toBeNull());
    const count = vi.mocked(getTaskStatus).mock.calls.length;
    expect(count).toBe(2);
    for (let i = 0; i < count - 1; i++) await act(async () => { statuses.at(i).resolve(task()); });
    await expect(result.current.send({ message: "next", model: null })).rejects.toBeInstanceOf(ChatTurnBusy);
    await act(async () => { statuses.at(count - 1).resolve(task()); });
    await act(async () => { await result.current.send({ message: "next", model: null }); });
    expect(sendMessage).toHaveBeenCalledTimes(1);
  });

  it("keeps a callback-only rerender out of the loading effect and uses the latest send config", async () => {
    const statusRead = deferred<TaskStatus>();
    vi.mocked(getTaskStatus).mockReturnValueOnce(statusRead.promise).mockResolvedValue(task());
    const { result, rerender } = renderHook(
      ({ limit }) => useChatSession(SID, { expectedSurface: "assistant", buildSendConfig: () => ({ charLimit: limit }) }),
      { wrapper: Wrapper, initialProps: { limit: 100 } },
    );
    await waitFor(() => expect(result.current.session).not.toBeNull());
    rerender({ limit: 200 });
    expect(getSession).toHaveBeenCalledTimes(1);
    expect(getTaskStatus).toHaveBeenCalledTimes(1);
    await expect(result.current.send({ message: "next", model: null })).rejects.toBeInstanceOf(ChatTurnBusy);

    await act(async () => { statusRead.resolve(task()); });
    await act(async () => { await result.current.send({ message: "next", model: null }); });
    expect(sendMessage).toHaveBeenCalledTimes(1);
    expect(sendMessage).toHaveBeenCalledWith(SID, expect.objectContaining({ message: "next", charLimit: 200 }));
  });
});
