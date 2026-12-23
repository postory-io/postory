/**
 * The resumable publish batch is per USER, and it has to be able to end.
 *
 * The batch was parked under one fixed localStorage key with no owner and no
 * auth gate on the restore, so:
 *  - a signed-out visitor (any page, /login included) got "Resuming publish to N
 *    accounts..." and a 401 poll every two seconds;
 *  - the next person to sign in on that browser got someone else's batch, whose
 *    status endpoint returns no rows to them — and an empty result was treated
 *    as a blip, so it polled forever and the toast came back on every reload.
 */
import { renderWithProviders as render, screen, waitFor } from "@/test/render";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AuthContext } from "@/contexts/AuthContext";
import { ApiError } from "@/services/api";
import { makeUser } from "@/test/factories/user";
import { makeAuthValue } from "@/test/render/providers";

import { PublishTaskProvider, usePublishTask } from "./PublishTaskProvider";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());
vi.mock("@/services/publish-tasks", () => ({
  createPublishTask: vi.fn(),
  createPublishBatch: vi.fn(),
  dismissPublishFailures: vi.fn(async () => ({ dismissed: 0 })),
  getPublishFailures: vi.fn(async () => ({ groups: [] })),
  // Every batch in here is unknown to the server — the terminal case.
  getPublishTasksStatus: vi.fn(async () => ({ tasks: [] })),
}));

const LEGACY_KEY = "postory-active-publish-batches";
const keyFor = (userId: string) => `${LEGACY_KEY}:${userId}`;

const savedBatch = JSON.stringify([
  {
    batchId: "batch-1",
    taskIds: ["task-1", "task-2"],
    postId: "post-1",
    connectionIds: ["conn-1", "conn-2"],
  },
]);

async function toastSpy() {
  return vi.mocked((await import("sonner")).toast);
}

/** The provider under a switchable signed-in user. */
function Harness({
  userId,
  isLoading = false,
}: {
  userId: string | null;
  isLoading?: boolean;
}) {
  return (
    <AuthContext.Provider
      value={makeAuthValue({
        user: userId ? makeUser({ id: userId }) : null,
        isLoading,
      })}
    >
      <PublishTaskProvider>
        <span>app</span>
      </PublishTaskProvider>
    </AuthContext.Provider>
  );
}

beforeEach(() => {
  localStorage.clear();
});

describe("restoring a publish batch", () => {
  it("resumes the signed-in user's own batch", async () => {
    localStorage.setItem(keyFor("user-a"), savedBatch);

    render(<Harness userId="user-a" />);
    const toast = await toastSpy();

    await waitFor(() =>
      expect(toast.loading).toHaveBeenCalledWith(
        "Resuming publish to 2 channels...",
        expect.anything(),
      ),
    );
  });

  it("never resumes another user's batch", async () => {
    localStorage.setItem(keyFor("user-a"), savedBatch);

    render(<Harness userId="user-b" />);
    await screen.findByText("app");
    const toast = await toastSpy();

    expect(toast.loading).not.toHaveBeenCalled();
  });

  it("stays quiet while signed out", async () => {
    localStorage.setItem(keyFor("user-a"), savedBatch);

    render(<Harness userId={null} />);
    await screen.findByText("app");
    const toast = await toastSpy();

    expect(toast.loading).not.toHaveBeenCalled();
  });

  it("reads no publish failures for an unverified user (a 401 on every mount)", async () => {
    const { getPublishFailures } = await import("@/services/publish-tasks");
    vi.mocked(getPublishFailures).mockClear();

    render(
      <AuthContext.Provider
        value={makeAuthValue({ user: makeUser({ id: "user-a", is_email_verified: false }) })}
      >
        <PublishTaskProvider>
          <span>app</span>
        </PublishTaskProvider>
      </AuthContext.Provider>,
    );
    await screen.findByText("app");

    expect(getPublishFailures).not.toHaveBeenCalled();
  });

  it("waits for the auth bootstrap instead of guessing", async () => {
    localStorage.setItem(keyFor("user-a"), savedBatch);

    render(<Harness userId="user-a" isLoading />);
    await screen.findByText("app");
    const toast = await toastSpy();

    expect(toast.loading).not.toHaveBeenCalled();
  });

  it("drops the unowned pre-scoping key on sight", async () => {
    localStorage.setItem(LEGACY_KEY, savedBatch);

    render(<Harness userId="user-a" />);
    await screen.findByText("app");
    const toast = await toastSpy();

    await waitFor(() => expect(localStorage.getItem(LEGACY_KEY)).toBeNull());
    expect(toast.loading).not.toHaveBeenCalled();
  });
});

describe("signing out / switching account", () => {
  it("drops the key of the user who is leaving", async () => {
    localStorage.setItem(keyFor("user-a"), savedBatch);
    const view = render(<Harness userId="user-a" />);
    await screen.findByText("app");

    view.rerender(<Harness userId={null} />);

    await waitFor(() => expect(localStorage.getItem(keyFor("user-a"))).toBeNull());
  });

  it("does not resume the previous user's batch for the next one", async () => {
    localStorage.setItem(keyFor("user-a"), savedBatch);
    localStorage.setItem(keyFor("user-b"), savedBatch);
    const view = render(<Harness userId="user-a" />);
    const toast = await toastSpy();
    await waitFor(() => expect(toast.loading).toHaveBeenCalledTimes(1));
    toast.loading.mockClear();

    view.rerender(<Harness userId="user-b" />);

    // user-a's key is gone; user-b's own batch is theirs to resume.
    await waitFor(() => expect(localStorage.getItem(keyFor("user-a"))).toBeNull());
    await waitFor(() => expect(toast.loading).toHaveBeenCalledTimes(1));
  });
});

describe("a batch the status endpoint no longer knows", () => {
  it("is terminal — the toast is dismissed and the batch forgotten", async () => {
    localStorage.setItem(keyFor("user-a"), savedBatch);

    render(<Harness userId="user-a" />);
    const toast = await toastSpy();

    // The rows are written before POST /batch answers, so no rows for a batch id
    // we are tracking means they are gone — not that they are on their way.
    await waitFor(() => expect(toast.dismiss).toHaveBeenCalled());
    await waitFor(() => expect(localStorage.getItem(keyFor("user-a"))).toBe("[]"));
  });
});

/**
 * The 409 introduced.
 *
 * A delivery already queued for this (post, account) makes a publish-now refuse
 * instead of double-posting (`back/app/services/publish/claims.py`). The reason
 * reached the user, but nothing said what to do about it — and every surface that
 * can publish also lists the post's deliveries, so the fix is on screen already.
 */
describe("a delivery that already claims this post and account", () => {
  function ConflictHarness() {
    const { dispatchPublish } = usePublishTask();
    return (
      <button
        type="button"
        onClick={() => void dispatchPublish("post-1", "conn-1", "hi", "x")}
      >
        publish
      </button>
    );
  }

  async function clickPublish(detail: string, code: string | null, status = 409) {
    const { createPublishTask } = await import("@/services/publish-tasks");
    vi.mocked(createPublishTask).mockRejectedValueOnce(
      new ApiError(status, detail, {
        method: "POST",
        endpoint: "/api/publish-tasks/",
        body: code ? { detail, code } : { detail },
      }),
    );
    render(
      <AuthContext.Provider value={makeAuthValue({ user: makeUser({ id: "user-a" }) })}>
        <PublishTaskProvider>
          <ConflictHarness />
        </PublishTaskProvider>
      </AuthContext.Provider>,
    );
    await userEvent.click(await screen.findByRole("button", { name: "publish" }));
    return vi.mocked((await import("sonner")).toast);
  }

  it("keeps the server's sentence and adds where to see it", async () => {
    const toast = await clickPublish(
      "Part of this post is already live on that account and the rest is scheduled. Change that delivery's time to send the rest.",
      "delivery_claimed",
    );

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        "Part of this post is already live on that account and the rest is scheduled. Change that delivery's time to send the rest.",
        expect.objectContaining({
          description: "It’s being sent now, or part of it is already live. Open the post to see where it stands.",
        }),
      ),
    );
  });

  it("does the same for a dispatch already at the platform", async () => {
    const toast = await clickPublish(
      "This post is already being published to that account.",
      "delivery_claimed",
    );

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        "This post is already being published to that account.",
        expect.objectContaining({ description: expect.any(String) }),
      ),
    );
  });

  it("leaves an unrelated 409 exactly as it was — reason only, no next step", async () => {
    const toast = await clickPublish("Reconnect @alice before publishing", "reconnect_required");

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith("Reconnect @alice before publishing"),
    );
  });
});

/**
 * A Retry the server refuses with 409 ("This post already went out
 * to that account.", delivery_superseded) left the failures pop-up, its Retry and
 * the "1 failed publish" badge on screen until a reload.
 */
describe("a Retry the server refuses with 409", () => {
  function RetryHarness({ retryTaskIds }: { retryTaskIds?: string[] }) {
    const { dispatchBatch } = usePublishTask();
    return (
      <button
        type="button"
        onClick={() => void dispatchBatch("post-1", ["conn-1"], undefined, retryTaskIds)}
      >
        retry
      </button>
    );
  }

  async function clickRetry(status: number, retryTaskIds: string[] | undefined = ["pt-1"]) {
    const { createPublishBatch, getPublishFailures } = await import("@/services/publish-tasks");
    vi.mocked(createPublishBatch).mockRejectedValueOnce(
      new ApiError(status, "This post already went out to that account.", {
        method: "POST",
        endpoint: "/api/publish-tasks/batch",
        body: { detail: "This post already went out to that account.", code: "delivery_superseded" },
      }),
    );
    const finished = vi.fn();
    window.addEventListener("postory:publish-batch-finished", finished);
    render(
      <AuthContext.Provider value={makeAuthValue({ user: makeUser({ id: "user-a" }) })}>
        <PublishTaskProvider>
          <RetryHarness retryTaskIds={retryTaskIds} />
        </PublishTaskProvider>
      </AuthContext.Provider>,
    );
    await waitFor(() => expect(getPublishFailures).toHaveBeenCalled());
    vi.mocked(getPublishFailures).mockClear();
    await userEvent.click(await screen.findByRole("button", { name: "retry" }));
    await waitFor(async () => expect((await toastSpy()).error).toHaveBeenCalled());
    window.removeEventListener("postory:publish-batch-finished", finished);
    return { getPublishFailures, finished };
  }

  it("rereads the failures and tells the cards, keeping the toast", async () => {
    const { getPublishFailures, finished } = await clickRetry(409);

    await waitFor(() => expect(getPublishFailures).toHaveBeenCalledTimes(1));
    expect(finished).toHaveBeenCalledTimes(1);
    expect((await toastSpy()).error).toHaveBeenCalledWith("This post already went out to that account.");
  });

  it("leaves the list alone on another refusal", async () => {
    const { getPublishFailures, finished } = await clickRetry(500);

    expect(getPublishFailures).not.toHaveBeenCalled();
    expect(finished).not.toHaveBeenCalled();
  });
});
