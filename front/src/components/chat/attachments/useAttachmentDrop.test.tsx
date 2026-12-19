/** Paste and drop on the composer: files go to the queue, words stay a paste, the target lights while files hover. */
import { fireEvent } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { jpegFile } from "@/test/fakes/files";
import { renderWithProviders, screen } from "@/test/render";

import { useAttachmentDrop } from "./useAttachmentDrop";

function Target({ addFiles, enabled = true }: { addFiles: (files: File[]) => void; enabled?: boolean }) {
  const drop = useAttachmentDrop(addFiles, enabled);
  return (
    <div data-testid="target" data-active={drop.isDragging ? "yes" : "no"} {...drop.handlers}>
      <textarea data-testid="field" />
    </div>
  );
}

const files = (list: File[], types = ["Files"]) => ({ files: list, types, getData: () => "", dropEffect: "none" });

describe("useAttachmentDrop", () => {
  it("adds pasted images and leaves a text paste alone", () => {
    const addFiles = vi.fn();
    renderWithProviders(<Target addFiles={addFiles} />);
    const shot = jpegFile(1000, "screenshot.jpg");

    const pasted = fireEvent.paste(screen.getByTestId("field"), { clipboardData: { files: [shot], getData: () => "" } });
    expect(pasted).toBe(false); // default prevented: no file name pasted as text
    expect(addFiles).toHaveBeenCalledWith([shot]);

    addFiles.mockClear();
    const text = fireEvent.paste(screen.getByTestId("field"), { clipboardData: { files: [shot], getData: () => "A1\tB1" } });
    expect(text).toBe(true);
    expect(addFiles).not.toHaveBeenCalled();
  });

  it("lights the target while files hover and adds the dropped ones", () => {
    const addFiles = vi.fn();
    renderWithProviders(<Target addFiles={addFiles} />);
    const target = screen.getByTestId("target");
    const photo = jpegFile();

    fireEvent.dragEnter(target, { dataTransfer: files([photo]) });
    expect(target).toHaveAttribute("data-active", "yes");
    fireEvent.dragLeave(target, { dataTransfer: files([photo]) });
    expect(target).toHaveAttribute("data-active", "no");

    fireEvent.dragEnter(target, { dataTransfer: files([photo]) });
    fireEvent.drop(target, { dataTransfer: files([photo]) });
    expect(target).toHaveAttribute("data-active", "no");
    expect(addFiles).toHaveBeenCalledWith([photo]);
  });

  it("ignores a dragged link and everything when off", () => {
    const addFiles = vi.fn();
    const { rerender } = renderWithProviders(<Target addFiles={addFiles} />);
    const target = screen.getByTestId("target");
    fireEvent.dragEnter(target, { dataTransfer: files([], ["text/uri-list"]) });
    expect(target).toHaveAttribute("data-active", "no");

    rerender(<Target addFiles={addFiles} enabled={false} />);
    fireEvent.drop(target, { dataTransfer: files([jpegFile()]) });
    fireEvent.paste(screen.getByTestId("field"), { clipboardData: { files: [jpegFile()], getData: () => "" } });
    expect(addFiles).not.toHaveBeenCalled();
  });
});
