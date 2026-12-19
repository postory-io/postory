import { beforeEach, describe, expect, it, vi } from "vitest";
import { renderWithProviders as render, screen, userEvent } from "@/test/render";
import { stubClipboard } from "@/test/fakes/browser";
import * as service from "@/services/postShareLinks";
import { SharePreviewButton } from "./SharePreviewButton";

vi.mock("@/services/postShareLinks", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/services/postShareLinks")>();
  return { ...real, getShareLink: vi.fn(), createShareLink: vi.fn(), revokeShareLink: vi.fn() };
});
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

const URL = "https://postory.io/p/tok123";

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(service.getShareLink).mockResolvedValue({ url: URL } as service.PostShareLink);
});

describe("SharePreviewButton Copy", () => {
  it("copies the link and says so", async () => {
    const { writeText } = stubClipboard();
    const { toast } = await import("sonner");
    render(<SharePreviewButton postId="p1" />);

    await userEvent.click(screen.getByRole("button", { name: "Share preview" }));
    await userEvent.click(await screen.findByRole("button", { name: "Copy" }));

    expect(screen.getByRole("textbox", { name: "Preview link" })).toHaveClass("ph-no-capture");
    expect(writeText).toHaveBeenCalledWith(URL);
    expect(toast.success).toHaveBeenCalledWith("Link copied");
  });

  it("says the copy failed when the browser refuses the clipboard", async () => {
    const { writeText } = stubClipboard();
    writeText.mockRejectedValue(new DOMException("Write permission denied.", "NotAllowedError"));
    const { toast } = await import("sonner");
    render(<SharePreviewButton postId="p1" />);

    await userEvent.click(screen.getByRole("button", { name: "Share preview" }));
    await userEvent.click(await screen.findByRole("button", { name: "Copy" }));

    expect(toast.error).toHaveBeenCalledWith("Couldn't copy the link. Select it in the field and copy it.");
    expect(toast.success).not.toHaveBeenCalled();
    expect(screen.getByRole("textbox", { name: "Preview link" })).toHaveValue(URL);
  });
});
