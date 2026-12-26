/**
 * A calendar card whose post can't be opened says so:
 * the overlay came and went, and a slot picked for the post was lost with it.
 */
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { toast } from "sonner";

import { markPublishIntent } from "@/components/calendar/cards/publishIntent";
import { ApiError } from "@/services/api";
import { getPost } from "@/services/posts";
import { makePost } from "@/test/factories";
import { IntlWrapper } from "@/test/render/providers";

import { useCalendarPostComposer } from "./useCalendarPostComposer";

vi.mock("@/services/posts", () => ({ getPost: vi.fn() }));
vi.mock("@/services/scheduled-posts", () => ({ listScheduledPosts: vi.fn(async () => ({ scheduledPosts: [] })) }));
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

const AT = "2027-01-15T09:00:00.000Z";
const mount = () => {
  const onPostGone = vi.fn();
  const view = renderHook(() => useCalendarPostComposer({ filterConnectionId: null, onPostGone }), { wrapper: IntlWrapper });
  return { ...view, onPostGone };
};
const retry = () => (vi.mocked(toast.error).mock.calls[0][1]?.action as unknown as { onClick: () => void }).onClick;
let logged: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(getPost).mockReset();
  vi.mocked(toast.error).mockReturnValue("failed-toast");
  logged = vi.spyOn(console, "error").mockImplementation(() => {});
});
afterEach(() => logged.mockRestore());

describe("opening a post from the calendar", () => {
  it("one that is gone says so and the calendar reads again", async () => {
    vi.mocked(getPost).mockRejectedValue(new ApiError(404, "Not found"));
    const { result, onPostGone } = mount();
    await act(() => result.current.openEditPostById("p1"));
    expect(vi.mocked(toast.error).mock.calls).toEqual([["That post no longer exists"]]);
    expect(onPostGone).toHaveBeenCalledTimes(1);
    expect(result.current.editOpen).toBe(false);
    expect(result.current.loadingDetail).toBe(false);
    expect(logged).not.toHaveBeenCalled();
  });

  it("a failed read offers Retry, which opens it at the same slot, account and Publish now", async () => {
    vi.mocked(getPost).mockRejectedValueOnce(new ApiError(500, "down"));
    const { result, onPostGone } = mount();
    markPublishIntent("p1");
    await act(() => result.current.openEditPostById("p1", { scheduledAt: AT, connectionId: "conn-a" }));
    expect(toast.error).toHaveBeenCalledExactlyOnceWith("Couldn't open that post", expect.objectContaining({
      action: expect.objectContaining({ label: "Retry" }),
    }));
    expect(onPostGone).not.toHaveBeenCalled();
    expect(logged).toHaveBeenCalledTimes(1);

    vi.mocked(getPost).mockResolvedValue(makePost({ id: "p1" }));
    await act(async () => retry()());
    expect(result.current.editOpen).toBe(true);
    expect(result.current.detailPost?.id).toBe("p1");
    expect(result.current.detailScheduledAt).toBe(AT);
    expect(result.current.detailConnectionId).toBe("conn-a");
    expect(result.current.detailPublishNow).toBe(true);
  });

  it("the Retry goes once another composer opens, so it never opens over what is typed there", async () => {
    vi.mocked(getPost).mockRejectedValue(new ApiError(500, "down"));
    const { result } = mount();
    await act(() => result.current.openEditPostById("p1"));
    expect(toast.dismiss).not.toHaveBeenCalled();
    act(() => result.current.openComposePost());
    expect(toast.dismiss).toHaveBeenCalledExactlyOnceWith("failed-toast");
    expect(result.current.composeOpen).toBe(true);
  });
});
