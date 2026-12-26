/**
 * The list's half of the `?focus=` link when its post's read fails:
 * the link was dropped with no word, so a reload did not try again.
 */
import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { toast } from "sonner";

import { ApiError } from "@/services/api";
import { getPost } from "@/services/posts";
import { makePost } from "@/test/factories";
import { fireToastAction } from "@/test/fakes/toast";
import { IntlWrapper } from "@/test/render/providers";
import type { Post } from "@/types/post";

import { useDraftDeepLinks } from "./useDraftDeepLinks";
import type { DraftFilters } from "./useDraftFilters";
import type { DraftsFeed } from "./useDraftsFeed";

vi.mock("@/services/posts", () => ({ getPost: vi.fn(), duplicatePost: vi.fn() }));
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

const filters = {
  searchParams: new URLSearchParams("view=posts&status=drafts&focus=p1"),
  statusParam: "drafts",
  focusParam: "p1",
  repurposeParam: null,
  filterConnectionId: null,
  handleSelectFilterConnection: vi.fn(),
} as unknown as DraftFilters;
const feed = {
  setPosts: vi.fn(),
  isLoading: false,
  isRefetching: false,
  isLoadingMore: false,
  loadError: false,
  refreshRowsForPosts: vi.fn(async () => {}),
  isListLoadInFlight: () => false,
  listLoads: 0,
};
type Props = { posts: Post[]; focusParam?: string | null; isLoadingMore?: boolean };
const mount = () => renderHook(
  ({ posts, focusParam = "p1", isLoadingMore = false }: Props) => useDraftDeepLinks({ ...filters, focusParam }, { ...feed, posts, isLoadingMore } as unknown as DraftsFeed),
  { wrapper: IntlWrapper, initialProps: { posts: [] } as Props },
);
const focusInAddress = () => new URLSearchParams(window.location.search).get("focus");

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(getPost).mockReset();
  window.history.replaceState(null, "", "/calendar?view=posts&status=drafts&focus=p1");
});

it("a failed read keeps the link, says so once, and Retry reads it again", async () => {
  vi.mocked(getPost).mockRejectedValue(new ApiError(500, "down"));
  const { result, rerender } = mount();
  await waitFor(() => expect(toast.error).toHaveBeenCalledExactlyOnceWith("Couldn't open that post", expect.objectContaining({
    action: expect.objectContaining({ label: "Retry" }),
  })));
  expect(focusInAddress()).toBe("p1");

  // The list changing under it is no reason to ask, or say so, again.
  await act(async () => rerender({ posts: [makePost({ id: "p2" })] }));
  expect(getPost).toHaveBeenCalledTimes(1);
  expect(toast.error).toHaveBeenCalledTimes(1);

  vi.mocked(getPost).mockResolvedValue(makePost({ id: "p1", status: "draft" }));
  act(() => fireToastAction(vi.mocked(toast.error)));
  await waitFor(() => expect(result.current.focusedPostId).toBe("p1"));
  expect(getPost).toHaveBeenCalledTimes(2);
  expect(focusInAddress()).toBeNull();
});

it.each(["onAutoClose", "onDismiss"] as const)("the toast closed with no Retry (%s) drops the link, so a second click reads it again", async (closed) => {
  vi.mocked(getPost).mockRejectedValue(new ApiError(500, "down"));
  const { rerender } = mount();
  await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1));
  const close = () => vi.mocked(toast.error).mock.calls[0][1]?.[closed]?.({ id: "t" });

  // Another post's link opened since stays; this one's goes, what else the address says by then kept.
  window.history.replaceState(null, "", "/calendar?view=posts&focus=p2");
  close();
  expect(focusInAddress()).toBe("p2");
  window.history.replaceState(null, "", "/calendar?view=posts&status=scheduled&focus=p1");
  close();
  expect(window.location.search).toBe("?view=posts&status=scheduled");

  await act(async () => rerender({ posts: [], focusParam: null }));
  await act(async () => rerender({ posts: [], focusParam: "p1" }));
  await waitFor(() => expect(getPost).toHaveBeenCalledTimes(2));
});

it("a post that is gone says so and drops the link, as before", async () => {
  vi.mocked(getPost).mockRejectedValue(new ApiError(404, "Not found"));
  mount();
  await waitFor(() => expect(toast.error).toHaveBeenCalledExactlyOnceWith("That post no longer exists"));
  await waitFor(() => expect(focusInAddress()).toBeNull());
});

it("a post past the first page stays in the middle while the pages before it load, until the user scrolls", async () => {
  const card = document.createElement("div");
  card.id = "post-p1";
  document.body.append(card);
  card.scrollIntoView = vi.fn();
  vi.mocked(getPost).mockResolvedValue(makePost({ id: "p1", status: "draft" }));
  const { result, rerender } = mount();
  await waitFor(() => expect(result.current.focusedPostId).toBe("p1"));
  await waitFor(() => expect(card.scrollIntoView).toHaveBeenCalled());

  vi.mocked(card.scrollIntoView).mockClear();
  await act(async () => rerender({ posts: [makePost({ id: "p2" }), makePost({ id: "p1" })] }));
  expect(card.scrollIntoView).toHaveBeenCalledWith({ block: "center" });

  vi.mocked(card.scrollIntoView).mockClear();
  window.dispatchEvent(new Event("wheel"));
  await act(async () => rerender({ posts: [makePost({ id: "p3" }), makePost({ id: "p1" })] }));
  expect(card.scrollIntoView).not.toHaveBeenCalled();
  card.remove();
});

it("a page slower than the follow's own time still brings the post back, and a change long after the last page does not", async () => {
  const card = document.createElement("div");
  card.id = "post-p1";
  document.body.append(card);
  card.scrollIntoView = vi.fn();
  vi.mocked(getPost).mockResolvedValue(makePost({ id: "p1", status: "draft" }));
  const { result, rerender } = mount();
  await waitFor(() => expect(result.current.focusedPostId).toBe("p1"));
  await waitFor(() => expect(card.scrollIntoView).toHaveBeenCalled());
  const start = Date.now();
  const now = vi.spyOn(Date, "now");

  const shown = [makePost({ id: "p1" })];
  await act(async () => rerender({ posts: shown, isLoadingMore: true }));
  vi.mocked(card.scrollIntoView).mockClear();
  now.mockReturnValue(start + 20_000);
  await act(async () => rerender({ posts: [makePost({ id: "p2" }), ...shown], isLoadingMore: false }));
  expect(card.scrollIntoView).toHaveBeenCalledWith({ block: "center" });

  vi.mocked(card.scrollIntoView).mockClear();
  now.mockReturnValue(start + 40_000);
  await act(async () => rerender({ posts: [makePost({ id: "p3" }), ...shown], isLoadingMore: false }));
  expect(card.scrollIntoView).not.toHaveBeenCalled();
  now.mockRestore();
  card.remove();
});
