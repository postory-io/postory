/**
 * A failed "Publish now" card's peek retries the deliveries that failed, as the
 * failures dialog does; every other card's peek has no Retry.
 */
import type { ReactNode } from "react";
import { act, renderHook } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";

import {
  EMPTY_PUBLISH_TASK_VALUE,
  PublishTaskContext,
  type PublishTaskContextType,
} from "@/components/post/publishing/publishingContext";
import { calendarPostItem } from "@/test/factories/calendar";
import { renderWithProviders, screen } from "@/test/render";

import { PostPeek } from "../move/PostPeek";
import { useDirectRetry } from "./useDirectRetry";

vi.mock("@/services/posts", () => ({ getPost: vi.fn(() => new Promise(() => {})) }));

const failedDirect = calendarPostItem({
  id: "direct:task-1",
  postId: "p1",
  delivery: "direct",
  status: "failed",
  socialConnectionId: "conn-threads",
});

type DispatchBatch = PublishTaskContextType["dispatchBatch"];

function withBatch(dispatchBatch: DispatchBatch) {
  function Wrapper({ children }: { children: ReactNode }) {
    return (
      <PublishTaskContext.Provider value={{ ...EMPTY_PUBLISH_TASK_VALUE, dispatchBatch }}>{children}</PublishTaskContext.Provider>
    );
  }
  return Wrapper;
}

describe("a failed Publish now's peek Retry", () => {
  test("retries that delivery on its account, and the card goes once it is accepted", async () => {
    const dispatchBatch = vi.fn<DispatchBatch>().mockResolvedValue(true);
    const onChanged = vi.fn();
    const onDone = vi.fn();
    const { result } = renderHook(() => useDirectRetry(failedDirect, onChanged, onDone), { wrapper: withBatch(dispatchBatch) });
    await act(() => result.current!.start());
    expect(dispatchBatch).toHaveBeenCalledWith("p1", ["conn-threads"], undefined, ["task-1"]);
    expect(onDone).toHaveBeenCalled();
    expect(onChanged).toHaveBeenCalledWith({ id: "direct:task-1", removed: true });
  });

  test("a refused retry keeps the card", async () => {
    const dispatchBatch = vi.fn<DispatchBatch>().mockResolvedValue(false);
    const onChanged = vi.fn();
    const { result } = renderHook(() => useDirectRetry(failedDirect, onChanged), { wrapper: withBatch(dispatchBatch) });
    await act(() => result.current!.start());
    expect(onChanged).not.toHaveBeenCalled();
  });

  test("no other card has it: a failed schedule, a published Publish now", () => {
    const wrapper = withBatch(vi.fn<DispatchBatch>());
    const scheduled = calendarPostItem({ id: "sp-1", status: "failed" });
    const sent = calendarPostItem({ id: "direct:task-2", delivery: "direct", status: "published" });
    expect(renderHook(() => useDirectRetry(scheduled), { wrapper }).result.current).toBeNull();
    expect(renderHook(() => useDirectRetry(sent), { wrapper }).result.current).toBeNull();
  });

  test("the peek shows Retry only when given one", () => {
    const del = { kind: null, label: "", busy: false, start: vi.fn() };
    const start = vi.fn();
    const { unmount } = renderWithProviders(
      <PostPeek item={failedDirect} onOpen={vi.fn()} onDuplicate={vi.fn()} duplicateBusy={false} del={del}
        retry={{ busy: false, start }} />,
    );
    screen.getByTestId("post-peek-retry").click();
    expect(start).toHaveBeenCalled();
    unmount();
    renderWithProviders(<PostPeek item={failedDirect} onOpen={vi.fn()} onDuplicate={vi.fn()} duplicateBusy={false} del={del} />);
    expect(screen.queryByTestId("post-peek-retry")).toBeNull();
  });
});
