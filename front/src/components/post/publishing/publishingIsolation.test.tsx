import { act, fireEvent } from "@testing-library/react";
import { StrictMode, useEffect, useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { renderWithProviders as render, screen } from "@/test/render";
import { AuthContext } from "@/contexts/AuthContext";
import { ProcessingSessionProvider, useProcessingSession } from "@/contexts/ProcessingSessionContext";
import { ThemeProvider } from "@/components/providers/ThemeProvider";
import { makeAuthValue } from "@/test/render/providers";
import { makeUser } from "@/test/factories/user";
import { toast } from "sonner";
import * as api from "@/services/publish-tasks";
import type { PublishTaskContextType } from "./publishingContext";
import { PublishTaskProvider, PUBLISH_BATCH_FINISHED_EVENT, usePublishTask } from "@/components/PublishTaskProvider";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());
vi.mock("@/services/publish-tasks", () => ({
  createPublishTask: vi.fn(), createPublishBatch: vi.fn(),
  getPublishTasksStatus: vi.fn(), getPublishFailures: vi.fn(), dismissPublishFailures: vi.fn(),
}));

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => { resolve = done; });
  return { promise, resolve };
}

const completed: api.PublishTaskStatus = {
  task_id: "task-1", status: "completed", platform: "x", connection_id: "conn-1",
};
const failed: api.PublishTaskStatus = { ...completed, status: "failed", publish_task_id: "publish-1" };
const onSuccess = vi.fn();

function Probe() {
  const { dispatchPublish, dispatchBatch, activeCount } = usePublishTask();
  return <>
    <button onClick={() => void dispatchPublish("post-1", "conn-1", "hello", "x", undefined, undefined, undefined, onSuccess)}>single</button>
    <button onClick={() => void dispatchBatch("post-1", ["conn-1"], onSuccess)}>batch</button>
    <span data-testid="active-count">{activeCount}</span>
  </>;
}

function Harness({ userId }: { userId: string | null }) {
  return <AuthContext.Provider value={makeAuthValue({ user: userId ? makeUser({ id: userId }) : null })}>
    <PublishTaskProvider><Probe /></PublishTaskProvider>
  </AuthContext.Provider>;
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.clearAllMocks();
  localStorage.clear();
  vi.mocked(api.getPublishFailures).mockResolvedValue({ groups: [] });
  vi.mocked(api.createPublishTask).mockResolvedValue({ task_id: "task-1", platform: "x" });
  vi.mocked(api.createPublishBatch).mockResolvedValue({ batch_id: "batch-1", tasks: [{ task_id: "task-1", platform: "x" }] });
  vi.mocked(api.getPublishTasksStatus).mockResolvedValue({ tasks: [completed] });
});
afterEach(() => { vi.useRealTimers(); });

async function click(name: "single" | "batch") {
  await act(async () => { fireEvent.click(screen.getByRole("button", { name })); });
}

it("keeps the root application's providers, form state, focus and scroll mounted through auth transitions", async () => {
  const mounted = vi.fn();
  const unmounted = vi.fn();
  function AppContent() {
    const [text, setText] = useState("");
    const { addProcessingSession, processingSessionIds } = useProcessingSession();
    useEffect(() => { mounted(); return unmounted; }, []);
    return <div data-testid="page-scroll">
      <input aria-label="unsaved post" value={text} onChange={(event) => setText(event.target.value)} />
      <button onClick={() => addProcessingSession("running-chat")}>track session</button>
      <span data-testid="processing-count">{processingSessionIds.size}</span>
    </div>;
  }
  function RootProviders({ userId, isLoading = false }: { userId: string | null; isLoading?: boolean }) {
    // These are actual descendants of PublishTaskProvider in app/layout.tsx.
    return <AuthContext.Provider value={makeAuthValue({ user: userId ? makeUser({ id: userId }) : null, isLoading })}>
      <PublishTaskProvider>
        <ProcessingSessionProvider><ThemeProvider><AppContent /></ThemeProvider></ProcessingSessionProvider>
      </PublishTaskProvider>
    </AuthContext.Provider>;
  }
  const view = render(<RootProviders userId={null} isLoading />);
  const input = screen.getByRole("textbox", { name: "unsaved post" });
  const scroll = screen.getByTestId("page-scroll");
  fireEvent.change(input, { target: { value: "still writing" } });
  fireEvent.click(screen.getByRole("button", { name: "track session" }));
  input.focus();
  scroll.scrollTop = 120;

  // Resolve bootstrap, sign out/in, then switch A → B → A as separate commits.
  for (const userId of ["a", null, "a", "b", "a"]) {
    view.rerender(<RootProviders userId={userId} />);
    await act(async () => {});
    expect(screen.getByRole("textbox", { name: "unsaved post" })).toBe(input);
    expect(input).toHaveValue("still writing");
    expect(document.activeElement).toBe(input);
    expect(screen.getByTestId("page-scroll")).toBe(scroll);
    expect(scroll.scrollTop).toBe(120);
    expect(screen.getByTestId("processing-count")).toHaveTextContent(/^1$/);
    expect(mounted).toHaveBeenCalledTimes(1);
    expect(unmounted).not.toHaveBeenCalled();
  }
});

describe("publishing ownership while requests are pending", () => {
  it("rejects public dispatch handles retained by an application child after its owner leaves", async () => {
    let retained: PublishTaskContextType | undefined;
    function AppWithRetainedHandlers() {
      const publishing = usePublishTask();
      return <button onClick={() => { retained = publishing; }}>remember handlers</button>;
    }
    function Root({ userId }: { userId: string }) {
      return <AuthContext.Provider value={makeAuthValue({ user: makeUser({ id: userId }) })}>
        <PublishTaskProvider><AppWithRetainedHandlers /></PublishTaskProvider>
      </AuthContext.Provider>;
    }
    const view = render(<Root userId="a" />);
    fireEvent.click(screen.getByRole("button", { name: "remember handlers" }));
    view.rerender(<Root userId="b" />);
    const handles = retained;
    if (!handles) throw new Error("Missing retained publishing handles");
    await act(async () => {
      expect(await handles.dispatchPublish("post-a", "conn-a", "hello", "x")).toBe(false);
      expect(await handles.dispatchBatch("post-a", ["conn-a"])).toBe(false);
    });
    expect(api.createPublishTask).not.toHaveBeenCalled();
    expect(api.createPublishBatch).not.toHaveBeenCalled();
  });

  it.each(["single", "batch"] as const)("ignores a %s dispatch response after switching away and back", async (kind) => {
    const request = deferred<api.PublishBatchResponse & api.PublishTaskResponse>();
    if (kind === "single") vi.mocked(api.createPublishTask).mockReturnValueOnce(request.promise);
    else vi.mocked(api.createPublishBatch).mockReturnValueOnce(request.promise);
    const view = render(<Harness userId="a" />);
    await click(kind);
    view.rerender(<Harness userId="b" />);
    view.rerender(<Harness userId="a" />);
    await act(async () => { request.resolve({ task_id: "task-1", platform: "x", batch_id: "batch-1", tasks: [completed] }); });
    expect(screen.getByTestId("active-count")).toHaveTextContent(/^0$/);
    expect(toast.loading).not.toHaveBeenCalled();
    expect(api.getPublishTasksStatus).not.toHaveBeenCalled();
    expect(localStorage.getItem("postory-active-publish-batches:a")).toBeNull();
  });

  it("ignores a failure read from the previous account and reads the new account", async () => {
    const request = deferred<api.PublishFailuresResponse>();
    vi.mocked(api.getPublishFailures).mockReturnValueOnce(request.promise);
    const view = render(<Harness userId="a" />);
    view.rerender(<Harness userId="b" />);
    await act(async () => { request.resolve({ groups: [{ post_id: "post-1", post_status: "draft", tasks: [failed] }] }); });
    expect(api.getPublishFailures).toHaveBeenCalledTimes(2);
    expect(screen.queryByTestId("publish-failures-button")).toBeNull();
  });

  it("clears a visible failure badge on account switch", async () => {
    vi.mocked(api.getPublishFailures).mockResolvedValueOnce({ groups: [{ post_id: "post-1", post_status: "draft", tasks: [failed] }] });
    const view = render(<Harness userId="a" />);
    await act(async () => {});
    // The dialogs and the badge load once there is something to show.
    await act(() => vi.dynamicImportSettled());
    expect(screen.getByTestId("publish-failures-button")).toHaveTextContent(/^1 failed publish$/);
    view.rerender(<Harness userId="b" />);
    await act(async () => {});
    expect(screen.queryByTestId("publish-failures-button")).toBeNull();
  });

  it.each(["single", "batch"] as const)("ignores a pending %s status response after sign-out", async (kind) => {
    const request = deferred<api.PublishTasksStatusResponse>();
    vi.mocked(api.getPublishTasksStatus).mockReturnValue(request.promise);
    const view = render(<Harness userId="a" />);
    await click(kind);
    await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
    expect(api.getPublishTasksStatus).toHaveBeenCalledTimes(1);
    view.rerender(<Harness userId={null} />);
    await act(async () => { request.resolve({ tasks: [completed] }); });
    expect(onSuccess).not.toHaveBeenCalled();
    expect(toast.success).not.toHaveBeenCalled();
    expect(screen.getByTestId("active-count")).toHaveTextContent(/^0$/);
  });
});

describe("poll ticks and terminal notifications", () => {
  it("keeps ownership valid through StrictMode effect cleanup and replay", async () => {
    render(<StrictMode><Harness userId="a" /></StrictMode>);
    await click("single");
    await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
    expect(onSuccess).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("active-count")).toHaveTextContent(/^0$/);
  });

  it("keeps completed batch results available to their owner, then ignores the old toast action after switching", async () => {
    const view = render(<Harness userId="a" />);
    await click("batch");
    const action = vi.mocked(toast.success).mock.calls[0][1]?.action;
    if (!action || typeof action !== "object" || !("onClick" in action)) throw new Error("Missing results action");
    render(<button onClick={action.onClick}>toast results</button>);
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "toast results" })); });
    await act(() => vi.dynamicImportSettled());
    expect(screen.getByRole("dialog")).toHaveTextContent("Published to all 1 channels.");
    view.rerender(<Harness userId="b" />);
    expect(screen.queryByRole("dialog")).toBeNull();
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "toast results" })); });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it.each(["single", "batch"] as const)("keeps only one %s status request in flight and notifies once", async (kind) => {
    const request = deferred<api.PublishTasksStatusResponse>();
    vi.mocked(api.getPublishTasksStatus).mockReturnValue(request.promise);
    const finished = vi.fn();
    window.addEventListener(PUBLISH_BATCH_FINISHED_EVENT, finished);
    const view = render(<Harness userId="a" />);
    try {
      await click(kind);
      await act(async () => { await vi.advanceTimersByTimeAsync(8000); });
      expect(api.getPublishTasksStatus).toHaveBeenCalledTimes(1);
      await act(async () => { request.resolve({ tasks: [completed] }); });
      await act(async () => { await vi.advanceTimersByTimeAsync(6000); });
      expect(onSuccess).toHaveBeenCalledTimes(1);
      expect(toast.success).toHaveBeenCalledTimes(1);
      // Single or batch, a finished publish tells the lists once.
      expect(finished).toHaveBeenCalledTimes(1);
      expect(screen.getByTestId("active-count")).toHaveTextContent(/^0$/);
      if (kind === "batch") expect(localStorage.getItem("postory-active-publish-batches:a")).toBe("[]");
    } finally {
      window.removeEventListener(PUBLISH_BATCH_FINISHED_EVENT, finished);
      view.unmount();
    }
  });
});
