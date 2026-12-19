import { act, fireEvent } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { renderWithProviders as render, screen } from "@/test/render";
import { AuthContext } from "@/contexts/AuthContext";
import { makeAuthValue } from "@/test/render/providers";
import { makeUser } from "@/test/factories/user";
import { toast } from "sonner";
import * as api from "@/services/publish-tasks";
import { CREDITS_SPENT_EVENT } from "@/services/usage";
import { PUBLISH_BATCH_FINISHED_EVENT } from "@/components/post/publishing/publishingContext";
import { PublishTaskProvider, usePublishTask } from "@/components/PublishTaskProvider";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());
vi.mock("@/services/publish-tasks", () => ({
  createPublishTask: vi.fn(), createPublishBatch: vi.fn(),
  getPublishTasksStatus: vi.fn(), getPublishFailures: vi.fn(), dismissPublishFailures: vi.fn(),
}));

const NOW = new Date(2026, 10, 15, 21, 30, 0);
const waiting: api.PublishTaskStatus = {
  task_id: "task-1", status: "processing", platform: "x", connection_id: "conn-1",
  published_part_count: 1, part_count: 2,
  next_part_at: new Date(NOW.getTime() + 5 * 60_000).toISOString(),
};
const done: api.PublishTaskStatus = {
  task_id: "task-1", status: "completed", platform: "x", connection_id: "conn-1",
};
const onSuccess = vi.fn();
const creditsSpent = vi.fn();

function Probe() {
  const { dispatchPublish, dispatchBatch } = usePublishTask();
  return <>
    <button onClick={() => void dispatchPublish("post-1", "conn-1", "hello", "x", undefined, undefined, undefined, onSuccess)}>single</button>
    <button onClick={() => void dispatchBatch("post-1", ["conn-1"], onSuccess)}>batch</button>
  </>;
}

beforeEach(() => {
  vi.useFakeTimers({ now: NOW });
  vi.clearAllMocks();
  localStorage.clear();
  window.addEventListener(CREDITS_SPENT_EVENT, creditsSpent);
  vi.mocked(api.getPublishFailures).mockResolvedValue({ groups: [] });
  vi.mocked(api.createPublishTask).mockResolvedValue({ task_id: "task-1", platform: "x" });
  vi.mocked(api.createPublishBatch).mockResolvedValue({ batch_id: "batch-1", tasks: [{ task_id: "task-1", platform: "x" }] });
  vi.mocked(api.getPublishTasksStatus).mockResolvedValue({ tasks: [waiting] });
});
afterEach(() => {
  window.removeEventListener(CREDITS_SPENT_EVENT, creditsSpent);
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

it("says once when the next part goes, lets the toast close, and follows the batch quietly to its end", async () => {
  const reload = vi.fn();
  window.addEventListener(PUBLISH_BATCH_FINISHED_EVENT, reload);
  renderProvider();
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "batch" })); });
  await advance(2000);

  expect(onSuccess).not.toHaveBeenCalled();
  expect(creditsSpent).not.toHaveBeenCalled();
  expect(toast.info).toHaveBeenCalledTimes(1);
  expect(vi.mocked(toast.info).mock.calls[0][0]).toMatch(/^Part 1 of 2 published — next part at 9:35/);
  expect(vi.mocked(toast.info).mock.calls[0][1]?.duration).toBeLessThan(10_000);
  // The cards read it again now, not when the whole thread is out.
  expect(reload).toHaveBeenCalledTimes(1);
  // Still resumable after a reload, with no toast.
  expect(JSON.parse(localStorage.getItem("postory-active-publish-batches:a")!)).toEqual([expect.objectContaining({ batchId: "batch-1", quiet: true })]);

  // While it waits it is not read every two seconds.
  const reads = vi.mocked(api.getPublishTasksStatus).mock.calls.length;
  const loading = vi.mocked(toast.loading).mock.calls.length;
  await advance(10_000);
  expect(vi.mocked(api.getPublishTasksStatus).mock.calls.length).toBe(reads);

  vi.mocked(api.getPublishTasksStatus).mockResolvedValue({ tasks: [done] });
  // Read again within 30 s (React flushes the finished batch between ticks).
  for (let tick = 0; tick < 15; tick += 1) await advance(2000);

  expect(toast.info).toHaveBeenCalledTimes(1);
  expect(vi.mocked(toast.loading).mock.calls.length).toBe(loading);
  expect(toast.success).not.toHaveBeenCalled();
  expect(reload).toHaveBeenCalledTimes(2);
  expect(onSuccess).toHaveBeenCalledTimes(1);
  expect(creditsSpent).toHaveBeenCalledTimes(1);
  expect(localStorage.getItem("postory-active-publish-batches:a")).toBe("[]");
  window.removeEventListener(PUBLISH_BATCH_FINISHED_EVENT, reload);
});

it("resumes a waiting batch after a reload with no toast, and still says it failed", async () => {
  localStorage.setItem("postory-active-publish-batches:a", JSON.stringify([
    { batchId: "batch-1", taskIds: ["task-1"], postId: "post-1", connectionIds: ["conn-1"], quiet: true },
  ]));
  renderProvider();
  await advance(2000);
  expect(toast.loading).not.toHaveBeenCalled();
  expect(toast.info).not.toHaveBeenCalled();

  vi.mocked(api.getPublishTasksStatus).mockResolvedValue({ tasks: [{ ...waiting, status: "failed", next_part_at: null }] });
  for (let tick = 0; tick < 16; tick += 1) await advance(2000);
  expect(vi.mocked(toast.error).mock.calls.at(-1)?.[0]).toBe("Part 1 of 2 went out on X, part 2 failed");
});

it("keeps the toast while another account of the batch is still being sent", async () => {
  vi.mocked(api.getPublishTasksStatus).mockResolvedValue({ tasks: [waiting, { ...done, task_id: "task-2", status: "processing" }] });
  renderProvider();
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "batch" })); });
  await advance(2000);
  expect(toast.info).not.toHaveBeenCalled();
});

it("lets a single publish's toast go while its thread waits, and reads the balance once it is out", async () => {
  renderProvider();
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "single" })); });
  await advance(2000);
  await advance(2000);

  expect(toast.info).toHaveBeenCalledTimes(1);
  expect(vi.mocked(toast.info).mock.calls[0][0]).toMatch(/^Part 1 of 2 published/);
  expect(creditsSpent).not.toHaveBeenCalled();

  vi.mocked(api.getPublishTasksStatus).mockResolvedValue({ tasks: [done] });
  await advance(2000);

  expect(toast.success).not.toHaveBeenCalled();
  expect(onSuccess).toHaveBeenCalledTimes(1);
  expect(creditsSpent).toHaveBeenCalledTimes(1);
});

it("says which part of a thread went out when the batch ends failed after part 1 (QA: was \"0 published, 1 failed\")", async () => {
  vi.mocked(api.getPublishTasksStatus).mockResolvedValue({ tasks: [{
    task_id: "task-1", status: "failed", platform: "x", connection_id: "conn-1",
    published_part_count: 1, part_count: 2, failure_code: "client_error",
  }] });
  renderProvider();
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "batch" })); });
  await advance(2000);

  expect(vi.mocked(toast.error).mock.calls.at(-1)?.[0]).toBe("Part 1 of 2 went out on X, part 2 failed");
});

it("names how many failed deliveries are part-way out when the batch had several", async () => {
  vi.mocked(api.createPublishBatch).mockResolvedValue({ batch_id: "batch-1", tasks: [
    { task_id: "task-1", platform: "x" }, { task_id: "task-2", platform: "threads" },
  ] });
  vi.mocked(api.getPublishTasksStatus).mockResolvedValue({ tasks: [
    { task_id: "task-1", status: "failed", platform: "x", connection_id: "conn-1", published_part_count: 1, part_count: 3 },
    { task_id: "task-2", status: "completed", platform: "threads", connection_id: "conn-2" },
  ] });
  renderProvider();
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "batch" })); });
  await advance(2000);

  expect(vi.mocked(toast.error).mock.calls.at(-1)?.[0]).toBe("1 published, 1 failed — 1 of them part-way out");
});

it("says an upload the network takes over several runs is uploading, never \"Part 0 of 1\"", async () => {
  vi.mocked(api.getPublishTasksStatus).mockResolvedValue({ tasks: [{
    task_id: "task-1", status: "processing", platform: "youtube", connection_id: "conn-1",
    delivery_stage: "uploading", next_part_at: new Date(NOW.getTime() + 2000).toISOString(),
  }] });
  renderProvider();
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "single" })); });
  await advance(2000);
  expect(vi.mocked(toast.loading).mock.calls.at(-1)?.[0]).toBe("Uploading to YouTube…");

  vi.mocked(api.getPublishTasksStatus).mockResolvedValue({ tasks: [{
    task_id: "task-1", status: "processing", platform: "youtube", connection_id: "conn-1", delivery_stage: "daily_limit",
  }] });
  await advance(2000);
  // Hours with nothing to watch: it says so once and closes.
  expect(vi.mocked(toast.info).mock.calls.at(-1)?.[0]).toBe("Waiting for YouTube's daily upload limit");
});
