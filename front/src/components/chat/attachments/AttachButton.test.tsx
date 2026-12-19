/** The composer's paperclip: a menu of the device and the library (pick-only, up to the places left). */
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { screen, userEvent, within } from "@/test/render";
import { renderWith } from "@/test/render/providers";

import { AttachButton } from "./AttachButton";

const libraryPage = {
  items: [{
    id: "a1", url: "https://cdn.test/lib/a1.jpg", media_type: "image", mime_type: "image/jpeg", file_size: 10,
    file_name: "beach.jpg", created_at: "2026-11-14T10:30:00Z", used_in_posts: 0,
  }],
  total: 1,
  usage: { files: 1, bytes: 10, max_bytes: null, over_limit: false },
};

describe("AttachButton", () => {
  it("offers the device and the library; the library hands its pick to the composer", async () => {
    server.use(http.get(api("/api/media-library"), () => HttpResponse.json(libraryPage)));
    const onFiles = vi.fn();
    const onLibraryPick = vi.fn();
    const click = vi.spyOn(HTMLInputElement.prototype, "click").mockImplementation(() => {});
    const user = userEvent.setup();
    renderWith(<AttachButton onFiles={onFiles} onLibraryPick={onLibraryPick} libraryRoom={3} />, { auth: true });

    await user.click(screen.getByRole("button", { name: "Attach photos, videos, audio or documents" }));
    expect(await screen.findByTestId("chat-attach-menu")).toHaveAttribute("data-side", "top");
    await user.click(await screen.findByRole("menuitem", { name: "From device" }));
    expect(click).toHaveBeenCalledTimes(1);
    click.mockRestore();

    await user.click(screen.getByRole("button", { name: "Attach photos, videos, audio or documents" }));
    await user.click(await screen.findByRole("menuitem", { name: "From library" }));
    const dialog = await screen.findByTestId("media-library-dialog");
    expect(within(dialog).getByText("Pick up to 3")).toBeInTheDocument();
    await user.click(await within(dialog).findByRole("button", { name: /^beach\.jpg/ }));
    await user.click(within(dialog).getByRole("button", { name: "Add 1 file" }));
    expect(onLibraryPick.mock.calls[0][0].map((a: { id: string }) => a.id)).toEqual(["a1"]);
  });

  it("lets the device picker choose documents by type and by extension", () => {
    renderWith(<AttachButton onFiles={vi.fn()} />);
    const accept = screen.getByTestId("chat-attach-input").getAttribute("accept")?.split(",") ?? [];
    expect(accept).toEqual(expect.arrayContaining([
      "image/jpeg", "application/pdf", "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
      "text/plain", "text/markdown", ".pdf", ".docx", ".txt", ".md",
    ]));
  });

  it("has no library once the message is full, and is a plain button without a library", async () => {
    const user = userEvent.setup();
    const view = renderWith(<AttachButton onFiles={vi.fn()} onLibraryPick={vi.fn()} libraryRoom={0} />, { auth: true });
    await user.click(screen.getByRole("button", { name: "Attach photos, videos, audio or documents" }));
    expect(await screen.findByRole("menuitem", { name: "From library" })).toHaveAttribute("data-disabled");
    view.unmount();

    const click = vi.spyOn(HTMLInputElement.prototype, "click").mockImplementation(() => {});
    renderWith(<AttachButton onFiles={vi.fn()} />, { auth: true });
    await user.click(screen.getByRole("button", { name: "Attach photos, videos, audio or documents" }));
    expect(click).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    click.mockRestore();
  });

  it("opens its menu when asked from outside (the start page's own-photo prompts), and pick-only lists no delete", async () => {
    server.use(http.get(api("/api/media-library"), () => HttpResponse.json(libraryPage)));
    const user = userEvent.setup();
    const props = { onFiles: vi.fn(), onLibraryPick: vi.fn(), libraryRoom: 10 };
    const view = renderWith(<AttachButton {...props} openSignal={0} />, { auth: true });
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();

    view.rerender(<AttachButton {...props} openSignal={1} />);
    expect(await screen.findByRole("menuitem", { name: "From device" })).toBeInTheDocument();
    // Below the paperclip, so the prompt seeded above it stays readable.
    expect(screen.getByTestId("chat-attach-menu")).toHaveAttribute("data-side", "bottom");
    await user.click(screen.getByRole("menuitem", { name: "From library" }));
    const dialog = await screen.findByTestId("media-library-dialog");
    await within(dialog).findByRole("button", { name: /^beach\.jpg/ });
    expect(within(dialog).queryByRole("button", { name: /^Delete beach\.jpg/ })).not.toBeInTheDocument();
  });
});
