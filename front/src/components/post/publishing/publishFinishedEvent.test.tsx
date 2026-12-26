import { act, fireEvent } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { renderWithProviders as render, screen } from "@/test/render";
import { AuthContext } from "@/contexts/AuthContext";
import { makeAuthValue } from "@/test/render/providers";
import { makeUser } from "@/test/factories/user";
import { toast } from "sonner";
import * as api from "@/services/publish-tasks";
import { CREDITS_SPENT_EVENT } from "@/services/usage";
import { PUBLISH_BATCH_FINISHED_EVENT, PublishTaskProvider, usePublishTask } from "@/components/PublishTaskProvider";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());
vi.mock("@/services/publish-tasks", () => ({
  createPublishTask: vi.fn(), createPublishBatch: vi.fn(),
  getPublishTasksStatus: vi.fn(), getPublishFailures: vi.fn(), dismissPublishFailures: vi.fn(),
}));

const failed: api.PublishTaskStatus = {
  task_id: "task-1", status: "failed", platform: "x", connection_id: "conn-1", failure_code: "client_error",
};
const onSuccess = vi.fn();
const onAccepted = vi.fn();
const creditsSpent = vi.fn();
const finished = vi.fn();
const onFinished = (event: Event) => finished((event as CustomEvent).detail);

function Probe() {
  const { dispatchPublish, dispatchBatch } = usePublishTask();
  return <>
    <button onClick={() => void dispatchPublish("post-1", "conn-1", "hello", "x", undefined, undefined, undefined, onSuccess)}>single</button>
    <button onClick={() => void dispatchBatch("post-1", ["conn-1"], onSuccess, undefined, onAccepted)}>batch</button>
  </>;
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.clearAllMocks();
  localStorage.clear();
  window.addEventListener(CREDITS_SPENT_EVENT, creditsSpent);
  window.addEventListener(PUBLISH_BATCH_FINISHED_EVENT, onFinished);
  vi.mocked(api.getPublishFailures).mockResolvedValue({ groups: [] });
  vi.mocked(api.createPublishTask).mockResolvedValue({ task_id: "task-1", platform: "x" });
  vi.mocked(api.createPublishBatch).mockResolvedValue({ batch_id: "batch-1", tasks: [{ task_id: "task-1", platform: "x" }] });
  vi.mocked(api.getPublishTasksStatus).mockResolvedValue({ tasks: [failed] });
});
afterEach(() => {
  window.removeEventListener(CREDITS_SPENT_EVENT, creditsSpent);
  window.removeEventListener(PUBLISH_BATCH_FINISHED_EVENT, onFinished);
  vi.useRealTimers();
});

function renderProvider() {
  render(<AuthContext.Provider value={makeAuthValue({ user: makeUser({ id: "a" }) })}>
    <PublishTaskProvider><Probe /></PublishTaskProvider>
  </AuthContext.Provider>);
}

async function advance(ms: number) {
  await act(async () => { await vi.advanceTimersByTimeAsync(ms); });
}

it("tells the lists a batch whose every channel failed has finished, so its card leaves Publishing", async () => {
  renderProvider();
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "batch" })); });
  await advance(2000);

  expect(finished).toHaveBeenCalledWith({ postId: "post-1" });
  // Nothing went out: no success callback, no balance read.
  expect(onSuccess).not.toHaveBeenCalled();
  expect(creditsSpent).not.toHaveBeenCalled();
});

it("tells the lists a failed single publish has finished", async () => {
  renderProvider();
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "single" })); });
  await advance(2000);

  expect(finished).toHaveBeenCalledWith({ postId: "post-1" });
  expect(onSuccess).not.toHaveBeenCalled();
});

it("hands the accepted batch ids to the receipt before the delivery settles", async () => {
  vi.mocked(api.getPublishTasksStatus).mockResolvedValue({ tasks: [{ ...failed, status: "processing" }] });
  renderProvider();
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "batch" })); });
  expect(onAccepted).toHaveBeenCalledWith({ batch_id: "batch-1", tasks: [{ task_id: "task-1", platform: "x" }] });
  expect(onSuccess).not.toHaveBeenCalled();
});

it.each(["single", "batch"])("a %s publish its user cancelled before the upload is no failure: no error toast, its card reloads", async (kind) => {
  vi.mocked(api.getPublishTasksStatus).mockResolvedValue({ tasks: [{ ...failed, failure_code: "cancelled" }] });
  renderProvider();
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: kind })); });
  await advance(2000);
  expect(finished).toHaveBeenCalledWith({ postId: "post-1" });
  expect(toast.error).not.toHaveBeenCalled();
  expect(toast.dismiss).toHaveBeenCalled();
});
