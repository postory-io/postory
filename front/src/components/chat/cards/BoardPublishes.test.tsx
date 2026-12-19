import { act } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { renderWithProviders as render, screen } from "@/test/render";
import * as api from "@/services/publish-tasks";
import type { ActionCard, ChatMessage, SessionPost } from "@/types/session";
import { BoardPublishLines, boardPublishes } from "./BoardPublishes";

vi.mock("@/services/publish-tasks", () => ({
  createPublishTask: vi.fn(), createPublishBatch: vi.fn(),
  getPublishTasksStatus: vi.fn(), getPublishFailures: vi.fn(), dismissPublishFailures: vi.fn(),
}));

const NOW = new Date("2026-12-16T18:30:00Z");
const message = (type: ChatMessage["type"], timestamp: string, cards?: ActionCard[]) =>
  ({ type, content: "x", timestamp, ...(cards ? { cards } : {}) }) as ChatMessage;
const post = {
  id: "p1", post: "Two parts", savedDraftId: "d1", dbPostId: null,
  placement: {
    state: "publishing", at: null, connectionIds: [], postId: "d1",
    publishes: [
      { taskId: "t-x", connectionId: "x1", at: "2026-12-16T18:21:00Z" },
      { taskId: "t-th", connectionId: "th1", at: "2026-12-16T18:21:00Z" },
    ],
  },
} as unknown as SessionPost;
const accounts = [
  { id: "x1", platform: "x", platform_username: "a", platform_display_name: null, platform_avatar_url: null },
  { id: "th1", platform: "threads", platform_username: "a", platform_display_name: null, platform_avatar_url: null },
];

beforeEach(() => vi.useFakeTimers({ now: NOW }));
afterEach(() => vi.useRealTimers());

it("puts a card's own Publish now under the reply it began after", () => {
  const messages = [
    message("user", "2026-12-16T18:00:00Z"), message("agent", "2026-12-16T18:01:00Z"),
    message("user", "2026-12-16T18:25:00Z"), message("agent", "2026-12-16T18:26:00Z"),
  ];
  const under = boardPublishes([post], messages);
  expect([...under.keys()]).toEqual([messages[1]]);
  expect(under.get(messages[1])![0].card).toMatchObject({ kind: "publish_status", taskIds: ["t-x", "t-th"], connectionIds: ["x1", "th1"], postId: "d1" });
});

it("leaves an account a reply's own status line already follows to that line", () => {
  const card = { kind: "publish_status", postId: "d1", sessionPostId: "p1", connectionIds: ["x1"], taskIds: ["old"] } as ActionCard;
  const messages = [message("agent", "2026-12-16T18:01:00Z", [card])];
  expect(boardPublishes([post], messages).get(messages[0])![0].card.connectionIds).toEqual(["th1"]);
});

it("says what went out and when the next part goes, reads it at that moment, and tells the board", async () => {
  const settled = vi.fn();
  const out: api.PublishTaskStatus = { task_id: "t-x", status: "completed", platform: "x", connection_id: "x1" };
  vi.mocked(api.getPublishTasksStatus).mockResolvedValue({ tasks: [out, {
    task_id: "t-th", status: "processing", platform: "threads", connection_id: "th1",
    published_part_count: 1, part_count: 2, next_part_at: "2026-12-16T18:45:00Z",
  }] });
  const publishes = [...boardPublishes([post], [message("agent", "2026-12-16T18:01:00Z")]).values()][0];
  render(<BoardPublishLines publishes={publishes} accounts={accounts} goingPosts={new Set(["p1"])} canRetry={false} onSettled={settled} onOpen={vi.fn()} />);
  await act(async () => { await vi.advanceTimersByTimeAsync(0); });

  expect(screen.getByText("Two parts")).toBeInTheDocument();
  expect(screen.getByText("Published · X")).toBeInTheDocument();
  expect(screen.getByTestId("action-publish-waiting")).toHaveTextContent("1 of 2 published · Threads · next part in 15 min");
  expect(settled).not.toHaveBeenCalled();

  // Past the ten minutes a line used to be followed for, the last part's end still lands.
  await act(async () => { await vi.advanceTimersByTimeAsync(14 * 60_000); });
  vi.mocked(api.getPublishTasksStatus).mockResolvedValue({ tasks: [out, { ...out, task_id: "t-th", platform: "threads", connection_id: "th1" }] });
  await act(async () => { await vi.advanceTimersByTimeAsync(2 * 60_000); });
  expect(screen.getByText("Published · Threads")).toBeInTheDocument();
  expect(screen.queryByTestId("action-publish-waiting")).toBeNull();
  expect(settled).toHaveBeenCalledTimes(1);
});
