import { beforeEach, describe, expect, test, vi } from "vitest";

import { renderWithProviders, screen, userEvent } from "@/test/render";
import * as labelsApi from "@/services/postLabels";
import { calendarPostItem } from "@/test/factories/calendar";
import { filterByLabels } from "@/services/calendarTimeline";

import { CalendarCardsProvider, parseLabelParam } from "./calendarCardsContext";
import { LabelFilter } from "./LabelFilter";
import { resetPostLabelsCache, usePostLabels } from "@/components/labels/usePostLabels";
import { act, renderHook, waitFor } from "@testing-library/react";

vi.mock("@/services/postLabels", () => ({
  listPostLabels: vi.fn(), createPostLabel: vi.fn(), attachPostLabel: vi.fn(), detachPostLabel: vi.fn(),
  updatePostLabel: vi.fn(), deletePostLabel: vi.fn(),
}));

const LAUNCH = { id: "l1", name: "Launch", color: "spot" };
const PROMO = { id: "l2", name: "Promo", color: "surface-lavender" };

beforeEach(() => {
  vi.clearAllMocks();
  resetPostLabelsCache();
});

function renderFilter(labelIds: string[], setLabelIds = vi.fn()) {
  renderWithProviders(
    <CalendarCardsProvider value={{ labelIds, setLabelIds }}>
      <LabelFilter />
    </CalendarCardsProvider>,
  );
  return setLabelIds;
}

describe("the toolbar tag filter", () => {
  test("a tag deleted in the page leaves the filter", async () => {
    vi.mocked(labelsApi.listPostLabels).mockResolvedValue({ labels: [LAUNCH, PROMO], colors: [], defaultColor: "spot" });
    vi.mocked(labelsApi.deletePostLabel).mockResolvedValue(undefined);
    const set = renderFilter(["l1", "l2"]);
    expect(await screen.findByTestId("calendar-label-filter")).toHaveTextContent("Tags · 2");
    const { result } = renderHook(() => usePostLabels());
    await waitFor(() => expect(result.current.loaded).toBe(true));
    await act(() => result.current.remove("l2"));
    expect(set).toHaveBeenCalledWith(["l1"]);
  });

  test("hidden while the user has no labels", async () => {
    vi.mocked(labelsApi.listPostLabels).mockResolvedValue({ labels: [], colors: [], defaultColor: "spot" });
    renderFilter([]);
    await vi.waitFor(() => expect(labelsApi.listPostLabels).toHaveBeenCalled());
    expect(screen.queryByTestId("calendar-label-filter")).toBeNull();
  });

  test("a failed read shows Try again, not nothing, and the retry brings the filter", async () => {
    vi.mocked(labelsApi.listPostLabels)
      .mockRejectedValueOnce(new Error("down"))
      .mockResolvedValue({ labels: [LAUNCH], colors: [], defaultColor: "spot" });
    renderFilter([]);
    const retry = await screen.findByTestId("calendar-label-filter-error");
    expect(retry).toHaveTextContent("Tags didn't load · Try again");
    await userEvent.click(retry);
    expect(await screen.findByTestId("calendar-label-filter")).toHaveTextContent("Tags");
    expect(screen.queryByTestId("calendar-label-filter-error")).toBeNull();
  });

  test("ticking labels adds each to the filter", async () => {
    vi.mocked(labelsApi.listPostLabels).mockResolvedValue({ labels: [LAUNCH, PROMO], colors: [], defaultColor: "spot" });
    const set = renderFilter(["l1"]);
    const trigger = await screen.findByTestId("calendar-label-filter");
    expect(trigger).toHaveTextContent("Tags · 1");
    await userEvent.click(trigger);
    await userEvent.click(await screen.findByRole("menuitemcheckbox", { name: /Promo/ }));
    expect(set).toHaveBeenCalledWith(["l1", "l2"]);
  });

  test("unticking takes one off", async () => {
    vi.mocked(labelsApi.listPostLabels).mockResolvedValue({ labels: [LAUNCH, PROMO], colors: [], defaultColor: "spot" });
    const set = renderFilter(["l1", "l2"]);
    await userEvent.click(await screen.findByTestId("calendar-label-filter"));
    await userEvent.click(await screen.findByRole("menuitemcheckbox", { name: /Launch/ }));
    expect(set).toHaveBeenCalledWith(["l2"]);
  });

  test("a filter from a link stays visible even before the labels load", () => {
    vi.mocked(labelsApi.listPostLabels).mockReturnValue(new Promise(() => {}));
    renderFilter(["l1"]);
    expect(screen.getByTestId("calendar-label-filter")).toBeInTheDocument();
  });
});

describe("the ?labels= param and the client filter", () => {
  test("parses, trims and de-duplicates", () => {
    expect(parseLabelParam(null)).toEqual([]);
    expect(parseLabelParam("a, b,a,,")).toEqual(["a", "b"]);
  });

  test("keeps posts carrying any wanted label; no filter keeps all", () => {
    const a = calendarPostItem({ labels: [LAUNCH] });
    const b = calendarPostItem({ labels: [PROMO] });
    const none = calendarPostItem();
    expect(filterByLabels([a, b, none], ["l1"])).toEqual([a]);
    expect(filterByLabels([a, b, none], ["l1", "l2"])).toEqual([a, b]);
    expect(filterByLabels([a, b, none], [])).toEqual([a, b, none]);
  });
});
