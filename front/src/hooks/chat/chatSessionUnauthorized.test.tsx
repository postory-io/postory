/**
 * A 401 on the Studio session path is answered by its code: an expired
 * login clears the token and goes to /login; `email_not_verified` is a signed-in
 * user who has not verified yet — the token stays and they go to /app's verify row.
 */
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AuthContext } from "@/contexts/AuthContext";
import { ProcessingSessionProvider } from "@/contexts/ProcessingSessionContext";
import { ApiError, getAuthToken, setAuthToken } from "@/services/api";
import { getSession, getTaskStatus, sendMessage, cancelTask, type TaskStatus } from "@/services/sessions";
import { makeUser } from "@/test/factories/user";
import { stubLocation } from "@/test/fakes/browser";
import { IntlWrapper } from "@/test/render";
import { makeAuthValue } from "@/test/render/providers";
import type { SessionDetail } from "@/types/session";

import { loadSession, resetSessionRedirectsForTest } from "./chatSessionErrors";
import { useChatSession } from "./useChatSession";

vi.mock("@/services/sessions", () => ({
  getSession: vi.fn(), getTaskStatus: vi.fn(), sendMessage: vi.fn(), cancelTask: vi.fn(),
}));
vi.mock("@/services/usage", () => ({ notifyCreditsSpent: vi.fn() }));

const SID = "s-401";

/** The two 401s get_current_user / get_current_active_user answer. */
const expired = () => new ApiError(401, "Could not validate credentials", { body: { detail: "Could not validate credentials" } });
const unverified = () =>
  new ApiError(401, "Email not verified", { body: { detail: "Email not verified", code: "email_not_verified" } });

function detail(): SessionDetail {
  return {
    id: SID, createdAt: "2026-11-20T08:00:00Z", surface: "posts", messages: [],
    latestPost: null, posts: [], archivedPosts: [], selectedPostId: null, parsedContent: null,
    webSearchResult: null, webSearchSources: null, kbSources: null, mode: null, postType: null,
    model: null, charLimit: null, languages: null, socialConnectionId: null,
    socialConnectionPlatform: null, socialConnectionUsername: null, socialConnectionAvatarUrl: null,
    isOwner: true, ownerName: null, ownerAvatarUrl: null, unsentMessage: null, studioSource: null,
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

let location: ReturnType<typeof stubLocation>;

beforeEach(() => {
  resetSessionRedirectsForTest();
  location = stubLocation("http://localhost:5550/studio/s-401");
  setAuthToken("tok");
  vi.mocked(getSession).mockReset().mockResolvedValue(detail());
  vi.mocked(getTaskStatus).mockReset().mockResolvedValue(task());
  vi.mocked(sendMessage).mockReset();
  vi.mocked(cancelTask).mockReset();
});

describe("loadSession — a 401 by its code", () => {
  it("an expired login clears the token and goes to /login", async () => {
    vi.mocked(getSession).mockRejectedValue(expired());
    await expect(loadSession(SID)).resolves.toBeNull();
    expect(getAuthToken()).toBeNull();
    expect(location.replace).toHaveBeenCalledExactlyOnceWith("/login");
  });

  it("an unverified email keeps the token and goes to /app's verify row", async () => {
    vi.mocked(getSession).mockRejectedValue(unverified());
    await expect(loadSession(SID)).resolves.toBeNull();
    expect(getAuthToken()).toBe("tok");
    expect(location.replace).toHaveBeenCalledExactlyOnceWith("/app");
  });
});

describe("useChatSession poll — a 401 by its code", () => {
  async function pollRefusedWith(err: ApiError) {
    const { result } = renderHook(() => useChatSession(SID, { expectedSurface: "posts" }), { wrapper: Wrapper });
    await waitFor(() => expect(result.current.session).not.toBeNull());
    vi.mocked(sendMessage).mockResolvedValue({ taskId: "t-1", session: null } as never);
    vi.mocked(getTaskStatus).mockRejectedValue(err);
    await act(async () => { await result.current.send({ message: "tea", model: null }); });
    await waitFor(() => expect(location.replace).toHaveBeenCalled());
  }

  it("an expired login mid-turn clears the token and goes to /login", async () => {
    await pollRefusedWith(expired());
    expect(getAuthToken()).toBeNull();
    expect(location.replace).toHaveBeenCalledExactlyOnceWith("/login");
  });

  it("an unverified email mid-turn keeps the token and goes to /app", async () => {
    await pollRefusedWith(unverified());
    expect(getAuthToken()).toBe("tok");
    expect(location.replace).toHaveBeenCalledExactlyOnceWith("/app");
  });
});
