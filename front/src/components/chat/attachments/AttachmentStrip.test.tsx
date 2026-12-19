/** The strip above the composer's text: progress, ×, a failure's reason and Retry. */
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { fireEvent, renderWithProviders, screen, within } from "@/test/render";

import { AttachmentStrip } from "./AttachmentStrip";
import type { AttachmentItem } from "./useChatAttachments";

const items: AttachmentItem[] = [
  { key: "a", name: "a.jpg", previewUrl: "blob:a", status: "uploading", progress: 30 },
  { key: "b", name: "b.jpg", previewUrl: "blob:b", status: "ready", progress: 100, photo: { id: "p", url: "u" } },
  { key: "c", name: "net.jpg", previewUrl: "blob:c", status: "error", progress: 0, error: "Upload failed.", retryable: true },
  { key: "d", name: "IMG.HEIC", previewUrl: null, status: "error", progress: 0, error: "A HEIC photo can't be attached. Save it as JPEG first.", retryable: false },
];

describe("AttachmentStrip", () => {
  it("shows each photo's state, removes one and retries a failed upload", async () => {
    const user = userEvent.setup();
    const remove = vi.fn();
    const retry = vi.fn();
    renderWithProviders(<AttachmentStrip items={items} notice="At most 10 photos per message — the rest were not added." remove={remove} retry={retry} />);

    const tiles = screen.getAllByTestId("chat-attachment");
    expect(tiles.map((t) => t.dataset.status)).toEqual(["uploading", "ready", "error", "error"]);
    expect(within(tiles[0]).getByRole("progressbar", { name: "Uploading 30%" })).toHaveAttribute("aria-valuenow", "30");

    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("net.jpg: Upload failed.");
    expect(alert).toHaveTextContent("IMG.HEIC: A HEIC photo can't be attached. Save it as JPEG first.");
    expect(alert).toHaveTextContent("At most 10 photos per message — the rest were not added.");
    // Retry only where trying again may help.
    expect(within(alert).getAllByRole("button", { name: "Retry" })).toHaveLength(1);

    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    expect(retry).toHaveBeenCalledWith("c");
    await user.click(within(tiles[1]).getByRole("button", { name: "Remove photo" }));
    expect(remove).toHaveBeenCalledWith("b");
  });

  it("shows a document as its icon and name, numbered by none, with progress, × and a refusal", async () => {
    const user = userEvent.setup();
    const remove = vi.fn();
    renderWithProviders(<AttachmentStrip items={[
      { key: "d1", name: "brief.pdf", previewUrl: null, document: true, status: "uploading", progress: 40 },
      { key: "d2", name: "notes.md", previewUrl: null, document: true, status: "ready", progress: 100, photo: { id: "d2", url: null, document: { name: "notes.md" } } },
      { key: "d3", name: "scan.pdf", previewUrl: null, document: true, status: "error", progress: 0, error: "No text found. A scanned PDF can't be read yet.", retryable: false },
    ]} notice={null} remove={remove} retry={vi.fn()} nextN={4} />);

    const tiles = screen.getAllByTestId("chat-attachment");
    expect(tiles.map((t) => within(t).getByTestId("chat-attachment-document").textContent)).toEqual(["PDFbrief.pdf", "MDnotes.md", "PDFscan.pdf"]);
    expect(within(tiles[0]).getByRole("progressbar", { name: "Uploading 40%" })).toBeInTheDocument();
    expect(screen.queryByTestId("chat-attachment-number")).not.toBeInTheDocument();
    expect(screen.queryByTestId("chat-attachment-open")).not.toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent(/^scan\.pdf: No text found\. A scanned PDF can't be read yet\.$/);
    await user.click(within(tiles[1]).getByRole("button", { name: "Remove document" }));
    expect(remove).toHaveBeenCalledWith("d2");
  });

  it("draws a failed photo and one the browser cannot draw as the neutral placeholder, never a broken image", () => {
    renderWithProviders(<AttachmentStrip items={[
      { key: "x", name: "notes-really-a-text-file-with-a-long-name.png", previewUrl: "blob:x", status: "error", progress: 0, error: "This file could not be read as an image.", retryable: false },
      { key: "y", name: "y.png", previewUrl: "blob:y", status: "uploading", progress: 10 },
    ]} notice={null} remove={vi.fn()} retry={vi.fn()} />);
    expect(screen.getByRole("alert")).toHaveTextContent("notes-really-a-text-…g-name.png: This file could not be read as an image.");
    const [failed, drawing] = screen.getAllByTestId("chat-attachment");
    expect(within(failed).queryByRole("img")).not.toBeInTheDocument();
    expect(within(failed).getByTestId("chat-attachment-placeholder")).toBeInTheDocument();

    fireEvent.error(within(drawing).getByRole("img"));
    expect(within(drawing).queryByRole("img")).not.toBeInTheDocument();
    expect(within(drawing).getByTestId("chat-attachment-placeholder")).toBeInTheDocument();
  });

  it("a library file being linked shows its picture with no spinner", () => {
    renderWithProviders(<AttachmentStrip items={[
      { key: "l", name: "lib.jpg", previewUrl: "https://cdn.test/lib.jpg", status: "uploading", progress: 0, linking: true },
    ]} notice={null} remove={vi.fn()} retry={vi.fn()} />);
    const tile = screen.getByTestId("chat-attachment");
    expect(within(tile).queryByRole("progressbar")).not.toBeInTheDocument();
    expect(within(tile).getByRole("img")).not.toHaveClass("opacity-60");
  });

  it("opens a tile full size, steps with the arrows and keys, and removes the one shown", async () => {
    const user = userEvent.setup();
    const remove = vi.fn();
    const shown: AttachmentItem[] = [
      { key: "p1", name: "one.jpg", previewUrl: "https://cdn.test/one.jpg", status: "ready", progress: 100, photo: { id: "x1", url: "u1" } },
      { key: "v1", name: "clip.mp4", previewUrl: "https://cdn.test/clip.mp4", video: true, durationSeconds: 65, status: "ready", progress: 100, photo: { id: "x2", url: "u2", video: true } },
    ];
    renderWithProviders(<AttachmentStrip items={shown} notice={null} remove={remove} retry={vi.fn()} />);
    // A video tile is its own frame with a play badge and its length, never a bare <video>.
    const [, videoTile] = screen.getAllByTestId("chat-attachment");
    expect(within(videoTile).getByTestId("chat-video-thumb")).toHaveTextContent("1:05");

    await user.click(screen.getByRole("button", { name: "Open one.jpg" }));
    const dialog = await screen.findByTestId("chat-attachment-preview");
    expect(within(dialog).getByRole("img", { name: "one.jpg" })).toHaveAttribute("src", "https://cdn.test/one.jpg");
    expect(within(dialog).getByTestId("media-viewer-position")).toHaveTextContent("1 / 2");
    await user.keyboard("{ArrowRight}");
    expect(dialog.querySelector("video")).toHaveAttribute("src", "https://cdn.test/clip.mp4");
    expect(dialog.querySelector("video")).toHaveAttribute("controls");
    await user.click(within(dialog).getByRole("button", { name: "Previous" }));
    expect(within(dialog).getByRole("img", { name: "one.jpg" })).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Remove from message" }));
    expect(remove).toHaveBeenCalledWith("p1");
  });

  it("an element's file shows its @, takes no number, and its × names the item", async () => {
    const user = userEvent.setup();
    const remove = vi.fn();
    const strip: AttachmentItem[] = [
      { key: "el", name: "Janet", previewUrl: "https://cdn.test/v.png", status: "ready", progress: 100, element: { slug: "janet", name: "Janet" } },
      { key: "new", name: "b.jpg", previewUrl: "blob:b", status: "ready", progress: 100, photo: { id: "p", url: "u" } },
    ];
    renderWithProviders(<AttachmentStrip items={strip} notice={null} remove={remove} retry={vi.fn()} nextN={4} />);

    const [element, photo] = screen.getAllByTestId("chat-attachment");
    expect(element).toHaveAttribute("title", "@janet · Janet");
    expect(within(element).getByTestId("chat-attachment-element")).toHaveTextContent("@");
    expect(within(element).queryByTestId("chat-attachment-number")).toBeNull();
    // The message's own file keeps the number the chat gives it.
    expect(within(photo).getByTestId("chat-attachment-number")).toHaveTextContent("4");
    await user.click(within(element).getByRole("button", { name: "Remove @janet" }));
    expect(remove).toHaveBeenCalledWith("el");
  });

  it("renders nothing with no photos and no notice", () => {
    const { container } = renderWithProviders(<AttachmentStrip items={[]} notice={null} remove={vi.fn()} retry={vi.fn()} />);
    expect(container).toBeEmptyDOMElement();
  });
});
