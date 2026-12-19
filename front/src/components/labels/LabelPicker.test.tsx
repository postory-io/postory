import { beforeEach, describe, expect, test, vi } from "vitest";

import { renderWithProviders, screen, userEvent } from "@/test/render";
import * as labelsApi from "@/services/postLabels";

import { LabelPicker } from "./LabelPicker";
import { resetPostLabelsCache } from "./usePostLabels";

vi.mock("@/services/postLabels", () => ({
  listPostLabels: vi.fn(), createPostLabel: vi.fn(), attachPostLabel: vi.fn(), detachPostLabel: vi.fn(),
  updatePostLabel: vi.fn(), deletePostLabel: vi.fn(),
}));
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

const LAUNCH = { id: "l1", name: "Launch", color: "spot" };

beforeEach(() => {
  vi.clearAllMocks();
  resetPostLabelsCache();
  vi.mocked(labelsApi.listPostLabels).mockResolvedValue({ labels: [LAUNCH], colors: ["spot", "accent"], defaultColor: "spot" });
});

describe("the label picker", () => {
  test("a tick turns a label on, another off", async () => {
    const onToggle = vi.fn();
    const { rerender } = renderWithProviders(<LabelPicker selectedIds={[]} onToggle={onToggle} />);
    await userEvent.click(await screen.findByRole("checkbox", { name: /Launch/ }));
    expect(onToggle).toHaveBeenCalledWith(LAUNCH, true);
    rerender(<LabelPicker selectedIds={["l1"]} onToggle={onToggle} />);
    await userEvent.click(screen.getByRole("checkbox", { name: /Launch/ }));
    expect(onToggle).toHaveBeenLastCalledWith(LAUNCH, false);
  });

  test("a new name makes the label and turns it on; a known name reuses it", async () => {
    const promo = { id: "l2", name: "Promo", color: "spot" };
    vi.mocked(labelsApi.createPostLabel).mockResolvedValue(promo);
    const onToggle = vi.fn();
    renderWithProviders(<LabelPicker selectedIds={[]} onToggle={onToggle} />);
    await screen.findByRole("checkbox", { name: /Launch/ });
    await userEvent.type(screen.getByRole("textbox", { name: "New tag name" }), "Promo{Enter}");
    await vi.waitFor(() => expect(onToggle).toHaveBeenCalledWith(promo, true));
    await userEvent.type(screen.getByRole("textbox", { name: "New tag name" }), "launch{Enter}");
    await vi.waitFor(() => expect(onToggle).toHaveBeenCalledWith(LAUNCH, true));
    expect(labelsApi.createPostLabel).toHaveBeenCalledTimes(1);
  });

  test("a locked plan changes nothing", async () => {
    const onToggle = vi.fn();
    renderWithProviders(<LabelPicker selectedIds={[]} onToggle={onToggle} blockWrite={() => true} />);
    await userEvent.click(await screen.findByRole("checkbox", { name: /Launch/ }));
    expect(onToggle).not.toHaveBeenCalled();
  });

  test("a list that failed to load says so and loads again on Try again", async () => {
    vi.mocked(labelsApi.listPostLabels).mockRejectedValueOnce(new Error("offline"));
    renderWithProviders(<LabelPicker selectedIds={[]} onToggle={vi.fn()} />);
    expect(await screen.findByTestId("label-picker-error")).toHaveTextContent("Couldn't load your tags.");
    expect(screen.queryByRole("status")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("checkbox", { name: /Launch/ })).toBeInTheDocument();
    expect(screen.queryByTestId("label-picker-error")).toBeNull();
  });

  describe("editing a tag", () => {
    const ZED = { id: "l9", name: "Zed", color: "accent" };

    test("the pencil opens the edit and never ticks the tag", async () => {
      const onToggle = vi.fn();
      renderWithProviders(<LabelPicker selectedIds={[]} onToggle={onToggle} />);
      await userEvent.click(await screen.findByRole("button", { name: "Edit Launch" }));
      expect(screen.getByRole("textbox", { name: "Tag name" })).toHaveValue("Launch");
      expect(onToggle).not.toHaveBeenCalled();
      await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
      await userEvent.click(screen.getByRole("checkbox", { name: /Launch/ }));
      expect(onToggle).toHaveBeenCalledWith(LAUNCH, true);
    });

    test("a rename saves the new name and re-sorts the list", async () => {
      vi.mocked(labelsApi.listPostLabels).mockResolvedValue({ labels: [LAUNCH, ZED], colors: ["spot"], defaultColor: "spot" });
      vi.mocked(labelsApi.updatePostLabel).mockResolvedValue({ ...LAUNCH, name: "Zoo" });
      renderWithProviders(<LabelPicker selectedIds={[]} onToggle={vi.fn()} />);
      await userEvent.click(await screen.findByRole("button", { name: "Edit Launch" }));
      const input = screen.getByRole("textbox", { name: "Tag name" });
      await userEvent.clear(input);
      await userEvent.type(input, "Zoo{Enter}");
      expect(labelsApi.updatePostLabel).toHaveBeenCalledWith("l1", { name: "Zoo" });
      await vi.waitFor(() =>
        expect(screen.getAllByRole("checkbox").map((b) => b.textContent)).toEqual(["Zed", "Zoo"]),
      );
    });

    test("a recolour sends only the colour", async () => {
      vi.mocked(labelsApi.updatePostLabel).mockResolvedValue({ ...LAUNCH, color: "accent" });
      renderWithProviders(<LabelPicker selectedIds={[]} onToggle={vi.fn()} />);
      await userEvent.click(await screen.findByRole("button", { name: "Edit Launch" }));
      expect(screen.getByRole("radio", { name: "spot" })).toHaveAttribute("aria-checked", "true");
      await userEvent.click(screen.getByRole("radio", { name: "accent" }));
      await userEvent.click(screen.getByRole("button", { name: "Save" }));
      expect(labelsApi.updatePostLabel).toHaveBeenCalledWith("l1", { color: "accent" });
      expect(await screen.findByRole("checkbox", { name: /Launch/ })).toBeInTheDocument();
    });

    test("a taken name says so and keeps the edit open", async () => {
      const { ApiError } = await import("@/services/api");
      vi.mocked(labelsApi.updatePostLabel).mockRejectedValue(
        new ApiError(409, { code: "label_name_taken", message: "You already have a tag with that name." }),
      );
      renderWithProviders(<LabelPicker selectedIds={[]} onToggle={vi.fn()} />);
      await userEvent.click(await screen.findByRole("button", { name: "Edit Launch" }));
      await userEvent.type(screen.getByRole("textbox", { name: "Tag name" }), "x{Enter}");
      const { toast } = await import("sonner");
      await vi.waitFor(() => expect(toast.error).toHaveBeenCalled());
      expect(screen.getByRole("textbox", { name: "Tag name" })).toHaveValue("Launchx");
    });

    test("delete asks first, then the tag leaves the list", async () => {
      vi.mocked(labelsApi.deletePostLabel).mockResolvedValue(undefined);
      renderWithProviders(<LabelPicker selectedIds={["l1"]} onToggle={vi.fn()} />);
      await userEvent.click(await screen.findByRole("button", { name: "Edit Launch" }));
      await userEvent.click(screen.getByRole("button", { name: "Delete" }));
      expect(screen.getByTestId("label-picker-delete-confirm")).toHaveTextContent(
        "Delete “Launch”? It comes off every post that has it. The posts stay.",
      );
      expect(labelsApi.deletePostLabel).not.toHaveBeenCalled();
      await userEvent.click(screen.getByRole("button", { name: "Delete tag" }));
      expect(labelsApi.deletePostLabel).toHaveBeenCalledWith("l1");
      await vi.waitFor(() => expect(screen.queryByRole("checkbox", { name: /Launch/ })).toBeNull());
    });

    test("a locked plan opens no edit", async () => {
      renderWithProviders(<LabelPicker selectedIds={[]} onToggle={vi.fn()} blockWrite={() => true} />);
      await userEvent.click(await screen.findByRole("button", { name: "Edit Launch" }));
      expect(screen.queryByRole("textbox", { name: "Tag name" })).toBeNull();
    });
  });
});
