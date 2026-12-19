/** A file dropped from the desktop or pasted on a composer card lands as its Upload's does. */
import { fireEvent } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { jpegFile } from "@/test/fakes/files";
import { renderWithProviders, screen } from "@/test/render";

import { PartCard } from "./PartCard";

const files = (list: File[]) => ({ files: list, types: ["Files"], getData: () => "", dropEffect: "none" });

describe("PartCard drop", () => {
  it("lights while files hover and hands the dropped and pasted ones to onFiles", () => {
    const onFiles = vi.fn();
    renderWithProviders(<PartCard data-testid="card" onFiles={onFiles}><textarea data-testid="field" /></PartCard>);
    const card = screen.getByTestId("card");
    const shot = jpegFile(1000, "photo.jpg");

    fireEvent.dragEnter(card, { dataTransfer: files([shot]) });
    expect(card).toHaveAttribute("data-drop-active", "true");
    fireEvent.drop(card, { dataTransfer: files([shot]) });
    expect(card).not.toHaveAttribute("data-drop-active");
    expect(onFiles).toHaveBeenCalledWith([shot]);

    onFiles.mockClear();
    fireEvent.paste(screen.getByTestId("field"), { clipboardData: { files: [shot], getData: () => "" } });
    expect(onFiles).toHaveBeenCalledWith([shot]);
  });

  it("leaves a drop to the browser where the card takes no files", () => {
    renderWithProviders(<PartCard data-testid="card"><textarea /></PartCard>);
    const card = screen.getByTestId("card");
    fireEvent.dragEnter(card, { dataTransfer: files([jpegFile(1000, "photo.jpg")]) });
    expect(card).not.toHaveAttribute("data-drop-active");
  });
});
