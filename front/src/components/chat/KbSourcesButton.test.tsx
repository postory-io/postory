/**
 * The "Sources" pill under an answer that cited sources. One thing here is a
 * contract, not decoration: a malformed/absent URL must degrade to a plain card
 * instead of throwing inside `new URL()`.
 *
 */
import { describe, expect, it } from "vitest";

import { renderWithProviders, screen, fireEvent, userEvent, within } from "@/test/render";
import type { KbSourceRef } from "@/types/session";

import { KbSourcesButton } from "./KbSourcesButton";

function kbSource(overrides: Partial<KbSourceRef> = {}): KbSourceRef {
  return {
    sourceId: `src-${Math.random().toString(36).slice(2, 8)}`,
    title: "How scheduling works",
    url: "https://www.postory.io/blog/scheduling",
    tags: ["docs"],
    ...overrides,
  };
}

describe("KbSourcesButton", () => {
  it("renders nothing when the answer cited no sources, so no empty pill appears", () => {
    const { container } = renderWithProviders(<KbSourcesButton sources={[]} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("says '1 source' for a single citation", () => {
    renderWithProviders(<KbSourcesButton sources={[kbSource()]} />);
    expect(screen.getByRole("button", { name: /1 source$/ })).toBeInTheDocument();
  });

  it("counts every source but previews at most three favicons", () => {
    renderWithProviders(
      <KbSourcesButton
        sources={[1, 2, 3, 4, 5].map((n) =>
          kbSource({ sourceId: `s${n}`, url: `https://site${n}.com/a` }),
        )}
      />,
    );

    const pill = screen.getByRole("button", { name: /5 sources$/ });
    expect(pill.querySelectorAll("img")).toHaveLength(3);
  });

  it("renders a source with no url as plain text and falls back to 'Untitled source'", async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <KbSourcesButton sources={[kbSource({ url: null, title: "" })]} />,
    );

    await user.click(screen.getByRole("button", { name: /1 source$/ }));

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("Untitled source")).toBeInTheDocument();
    expect(within(dialog).queryByRole("link")).not.toBeInTheDocument();
  });

  it("falls back to the bare hostname when a linked source has no title", async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <KbSourcesButton
        sources={[kbSource({ title: "", url: "https://www.example.com/guide" })]}
      />,
    );

    await user.click(screen.getByRole("button", { name: /1 source$/ }));

    const dialog = await screen.findByRole("dialog");
    // `www.` is stripped: the card shows "example.com", never the full URL.
    expect(within(dialog).getAllByText("example.com").length).toBeGreaterThan(0);
    expect(within(dialog).getByRole("link")).toHaveAttribute(
      "href",
      "https://www.example.com/guide",
    );
  });

  it("swaps a favicon that fails to load for the globe placeholder", () => {
    renderWithProviders(<KbSourcesButton sources={[kbSource()]} />);

    const pill = screen.getByRole("button", { name: /1 source$/ });
    const favicon = pill.querySelector("img");
    expect(favicon).not.toBeNull();
    // A favicon host never needs to know which chat asked for it.
    expect(favicon).toHaveAttribute("referrerpolicy", "no-referrer");

    fireEvent.error(favicon!);

    expect(pill.querySelector("img")).toBeNull();
    expect(pill.querySelector("svg")).not.toBeNull();
  });

  it("survives a malformed url: no favicon request, no throw out of new URL()", async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <KbSourcesButton sources={[kbSource({ url: "notaurl", title: "Broken ref" })]} />,
    );

    const pill = screen.getByRole("button", { name: /1 source$/ });
    expect(pill.querySelector("img")).toBeNull();

    await user.click(pill);
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("Broken ref")).toBeInTheDocument();
  });
});
