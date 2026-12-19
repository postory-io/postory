/** A reply's `media_saved` card: a connector's audio saved to Media plays in the chat with
 * "Open in Media"; an image shows small; read from the session payload's cards, so a reload shows it again. */
import { render, screen } from "@testing-library/react";
import { IntlProvider } from "react-intl";
import { describe, expect, it, vi } from "vitest";

import enMessages from "@/locales/en.json";
import { transformActionCards } from "@/services/actionCards";

import { StudioActionCards } from "./StudioActionCards";

function mount(raw: Parameters<typeof transformActionCards>[0]) {
  render(
    <IntlProvider locale="en" messages={enMessages} timeZone="UTC">
      <StudioActionCards cards={transformActionCards(raw) ?? []} accounts={[]} latest
        onOpenReceipt={vi.fn()} onOpenPlan={vi.fn()} onCancel={vi.fn()} onScheduleAt={vi.fn()} />
    </IntlProvider>,
  );
}

describe("SavedMediaCard", () => {
  it("plays a saved audio and opens Media; shows an image small", () => {
    mount([{
      kind: "media_saved",
      saved_files: [
        { asset_id: "a1", name: "Rachel preview.mp3", media_type: "audio", duration_seconds: 42, audio_n: 2, url: "https://cdn.test/a1.mp3" },
        { asset_id: "a2", name: "Cover.png", media_type: "image", url: "https://cdn.test/a2.png" },
      ],
    }]);
    const row = screen.getByTestId("audio-row");
    expect(row.textContent).toContain("Audio 2 · Rachel preview.mp3");
    expect(row.querySelector("audio")?.getAttribute("src")).toBe("https://cdn.test/a1.mp3");
    expect(screen.getByTestId("audio-duration").textContent).toBe("0:42");
    expect(screen.getAllByRole("link", { name: "Open in Media" }).map((a) => a.getAttribute("href")))
      .toEqual(["/media-library", "/media-library"]);
    expect(screen.getByTestId("saved-media-file").textContent).toContain("Cover.png");
  });

  it("shows nothing for a card with no files", () => {
    mount([{ kind: "media_saved", saved_files: [] }]);
    expect(screen.queryByTestId("saved-media-card")).toBeNull();
  });
});
