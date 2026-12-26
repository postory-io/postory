/** A turn's own id: it clears the pending bubble (never the same words of an earlier turn) and photos ride with it. */
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AuthContext } from "@/contexts/AuthContext";
import { ProcessingSessionProvider } from "@/contexts/ProcessingSessionContext";
import { getSession, getTaskStatus, sendMessage, type TaskStatus } from "@/services/sessions";
import { makeUser } from "@/test/factories/user";
import { IntlWrapper } from "@/test/render";
import { makeAuthValue } from "@/test/render/providers";
import type { ChatMessage, SessionDetail } from "@/types/session";

import { isTurnMessage, turnHasActivity } from "./turnActivity";
import { useChatSession } from "./useChatSession";

vi.mock("@/services/sessions", () => ({
  getSession: vi.fn(), getTaskStatus: vi.fn(), sendMessage: vi.fn(), cancelTask: vi.fn(),
}));
vi.mock("@/services/usage", () => ({ notifyCreditsSpent: vi.fn() }));

const SID = "photos-1";
const TS = "2026-11-17T08:00:00Z";
const user = (content: string, clientTurnId?: string, extra: Partial<ChatMessage> = {}): ChatMessage =>
  ({ type: "user", content, timestamp: TS, ...(clientTurnId ? { clientTurnId } : {}), ...extra });

function detail(messages: ChatMessage[]): SessionDetail {
  return {
    id: SID, createdAt: TS, surface: "assistant", messages,
    latestPost: null, posts: [], archivedPosts: [], selectedPostId: null, parsedContent: null,
    webSearchResult: null, webSearchSources: null, kbSources: null, mode: null, postType: null,
    model: null, charLimit: null, languages: null, socialConnectionId: null,
    socialConnectionPlatform: null, socialConnectionUsername: null, socialConnectionAvatarUrl: null,
    isOwner: true, ownerName: null, ownerAvatarUrl: null, unsentMessage: null, studioSource: null,
  };
}
const task = (status: TaskStatus["status"]): TaskStatus =>
  ({ status, taskId: status === "processing" ? "t1" : null, error: null, rescuePending: false, rescued: false });

function Wrapper({ children }: { children: ReactNode }) {
  return (
    <AuthContext.Provider value={makeAuthValue({ user: makeUser() })}>
      <ProcessingSessionProvider><IntlWrapper>{children}</IntlWrapper></ProcessingSessionProvider>
    </AuthContext.Provider>
  );
}

beforeEach(() => {
  vi.mocked(getSession).mockReset();
  vi.mocked(getTaskStatus).mockReset().mockResolvedValue(task("none"));
  vi.mocked(sendMessage).mockReset();
});

describe("turnActivity", () => {
  it("finds a turn's message by its id, and by words only where the message has no id", () => {
    const turn = { content: "same words", clientTurnId: "new" };
    expect(isTurnMessage(user("same words", "old"), turn)).toBe(false);
    expect(isTurnMessage(user("same words", "new"), turn)).toBe(true);
    expect(isTurnMessage(user("", "new"), { content: "", clientTurnId: "new" })).toBe(true);
    expect(isTurnMessage(user("same words"), turn)).toBe(true);
    expect(turnHasActivity([user("same words", "new"), { type: "tool_call", content: "x", timestamp: TS }], turn)).toBe(true);
    expect(turnHasActivity([user("same words", "old"), { type: "tool_call", content: "x", timestamp: TS }], turn)).toBe(false);
  });
});

describe("a sent turn's bubble", () => {
  afterEach(() => { vi.useRealTimers(); });

  it("stays while the transcript holds only an earlier turn of the same words, and goes when its own lands", async () => {
    const earlier = [user("same words", "old"), { type: "agent" as const, content: "first answer", timestamp: TS }];
    let transcript = detail(earlier);
    vi.mocked(getSession).mockImplementation(async () => transcript);
    vi.mocked(sendMessage).mockResolvedValue({ taskId: "t1", session: transcript });
    const { result } = renderHook(() => useChatSession(SID, { expectedSurface: "assistant" }), { wrapper: Wrapper });
    await waitFor(() => expect(result.current.isLoading).toBe(false));
    await waitFor(() => expect(getTaskStatus).toHaveBeenCalled());

    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date"] });
    const advance = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
    vi.mocked(getTaskStatus).mockResolvedValue(task("processing"));
    const photo = { id: "ph1", url: "https://cdn.test/ph1.jpg" };
    await act(async () => { await result.current.send({ message: "same words", model: null, photos: [photo] }); });

    const body = vi.mocked(sendMessage).mock.calls[0][1];
    expect(body).toMatchObject({ message: "same words", attachmentIds: ["ph1"], clientTurnId: expect.any(String) });
    expect(result.current.pendingMessage).toMatchObject({ content: "same words", clientTurnId: body.clientTurnId, photos: [photo] });

    // A poll that reads the earlier turn only: the bubble stays.
    const reads = vi.mocked(getSession).mock.calls.length;
    await advance(2000);
    expect(vi.mocked(getSession).mock.calls.length).toBe(reads + 1);
    expect(result.current.pendingMessage).not.toBeNull();

    transcript = detail([...earlier, user("same words", body.clientTurnId, { attachments: [{ ...photo, n: 1 }] })]);
    await advance(2000);
    expect(result.current.pendingMessage).toBeNull();
    expect(result.current.isProcessing).toBe(true);
  });

  it("sends a message of photos alone and keeps them for a retry", async () => {
    vi.mocked(getSession).mockResolvedValue(detail([]));
    vi.mocked(sendMessage).mockRejectedValueOnce(new Error("offline")).mockResolvedValue({ taskId: "t1", session: detail([]) });
    const { result } = renderHook(() => useChatSession(SID, { expectedSurface: "assistant" }), { wrapper: Wrapper });
    await waitFor(() => expect(result.current.isLoading).toBe(false));
    await waitFor(() => expect(getTaskStatus).toHaveBeenCalled());

    const photo = { id: "ph2", url: "https://cdn.test/ph2.jpg" };
    await act(async () => { await result.current.send({ message: "  ", model: null, photos: [photo] }).catch(() => {}); });
    expect(vi.mocked(sendMessage).mock.calls[0][1]).toMatchObject({ message: "", attachmentIds: ["ph2"] });
    expect(result.current.pendingMessage).toMatchObject({ failed: true, photos: [photo] });

    await act(async () => { result.current.retry(); });
    await waitFor(() => expect(sendMessage).toHaveBeenCalledTimes(2));
    const [first, second] = vi.mocked(sendMessage).mock.calls.map((c) => c[1]);
    expect(second).toMatchObject({ message: "", attachmentIds: ["ph2"] });
    // A retry is a new turn: its own id.
    expect(second.clientTurnId).not.toBe(first.clientTurnId);
  });

  it("sends nothing with no words and no photos", async () => {
    vi.mocked(getSession).mockResolvedValue(detail([]));
    const { result } = renderHook(() => useChatSession(SID, { expectedSurface: "assistant" }), { wrapper: Wrapper });
    await waitFor(() => expect(result.current.isLoading).toBe(false));
    await waitFor(() => expect(getTaskStatus).toHaveBeenCalled());
    await act(async () => { await result.current.send({ message: " ", model: null, photos: [] }); });
    expect(sendMessage).not.toHaveBeenCalled();
  });
});
