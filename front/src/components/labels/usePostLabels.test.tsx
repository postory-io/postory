import { beforeEach, describe, expect, test, vi } from "vitest";
import { act, renderHook, waitFor } from "@testing-library/react";

import * as labelsApi from "@/services/postLabels";
import { ApiError } from "@/services/api";

import { applyLabelEdits, resetPostLabelsCache, useDeletedLabelIds, useLiveLabels, usePostLabels } from "./usePostLabels";

vi.mock("@/services/postLabels", () => ({
  listPostLabels: vi.fn(), createPostLabel: vi.fn(), attachPostLabel: vi.fn(), detachPostLabel: vi.fn(),
  updatePostLabel: vi.fn(), deletePostLabel: vi.fn(),
}));

const A = { id: "a", name: "Alpha", color: "spot" };
const B = { id: "b", name: "Beta", color: "accent" };

beforeEach(() => {
  vi.clearAllMocks();
  resetPostLabelsCache();
  vi.mocked(labelsApi.listPostLabels).mockResolvedValue({ labels: [A, B], colors: ["spot", "accent"], defaultColor: "spot" });
});

async function loaded() {
  const hook = renderHook(() => ({ list: usePostLabels(), live: useLiveLabels([A, B]), deleted: useDeletedLabelIds() }));
  await waitFor(() => expect(hook.result.current.list.loaded).toBe(true));
  return hook;
}

describe("the shared tag list", () => {
  test("a rename re-sorts the list and shows on labels other reads carried", async () => {
    vi.mocked(labelsApi.updatePostLabel).mockResolvedValue({ ...A, name: "Zulu" });
    const { result } = await loaded();
    await act(() => result.current.list.update("a", { name: "Zulu" }));
    expect(result.current.list.labels.map((l) => l.name)).toEqual(["Beta", "Zulu"]);
    expect(result.current.live).toEqual([{ ...A, name: "Zulu" }, B]);
  });

  test("a delete takes the tag out of the list, off carried labels, and names it deleted", async () => {
    vi.mocked(labelsApi.deletePostLabel).mockResolvedValue(undefined);
    const { result } = await loaded();
    await act(() => result.current.list.remove("b"));
    expect(result.current.list.labels).toEqual([A]);
    expect(result.current.live).toEqual([A]);
    expect(result.current.deleted.has("b")).toBe(true);
  });

  test("a tag already gone (404) counts as deleted; another failure keeps it", async () => {
    vi.mocked(labelsApi.deletePostLabel)
      .mockRejectedValueOnce(new ApiError(500, { message: "boom" }))
      .mockRejectedValueOnce(new ApiError(404, { message: "Label not found" }));
    const { result } = await loaded();
    await expect(act(() => result.current.list.remove("b"))).rejects.toBeInstanceOf(ApiError);
    expect(result.current.list.labels).toEqual([A, B]);
    await act(() => result.current.list.remove("b"));
    expect(result.current.list.labels).toEqual([A]);
  });

  test("labels no edit touched keep their identity", () => {
    const labels = [A];
    expect(applyLabelEdits(labels, new Map([["b", null]]))).toBe(labels);
  });
});
