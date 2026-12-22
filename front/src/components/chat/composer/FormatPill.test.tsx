/**
 * The composer's format pill: an icon and only what is set, its full words in
 * the name; its panel's formats, lengths and the one language row; the popover is capped to the
 * room on its side and scrolls inside (QA: a 665px popover ran off a 900px screen).
 */
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import type { FormatOption, StudioFormatChoices, StudioFormatValue } from "@/components/studio/workspace/types";
import { renderWithProviders, screen, userEvent, within } from "@/test/render";

import { IsMobileOverrideProvider } from "@/hooks/useIsMobile";

import { FormatPill } from "./FormatPill";

const choices: StudioFormatChoices = {
  postTypes: [{ slug: "thread", name: "Thread" }],
  lengths: [{ slug: "short", name: "Short", short: "Short" }],
  languages: [{ slug: "en", name: "English", short: "EN" }],
  models: [{ slug: "sonnet", name: "Claude Sonnet 5.6", short: "Sonnet 5.6" }],
};
const model = choices.models[0];
const none: StudioFormatValue = { postType: null, length: null, language: null, model };

const LANGUAGES: FormatOption[] = [
  ["en", "English"], ["uk", "Ukrainian"], ["zh", "Chinese"], ["es", "Spanish"], ["fr", "French"], ["de", "German"], ["pl", "Polish"], ["it", "Italian"],
].map(([slug, name]) => ({ slug, name, short: slug.toUpperCase() }));

/** The pill over a composer's several languages. */
function Languages({ start = [], max = 5 }: { start?: string[]; max?: number }) {
  const [selected, setSelected] = useState(LANGUAGES.filter((l) => start.includes(l.slug)));
  return (
    <FormatPill
      value={none}
      choices={{ ...choices, languages: LANGUAGES }}
      onChange={vi.fn()}
      languages={{
        selected,
        max,
        onToggle: (option) => setSelected((was) => (was.includes(option) ? was.filter((l) => l !== option) : [...was, option])),
        onClear: () => setSelected([]),
      }}
    />
  );
}
const open = async () => userEvent.click(screen.getByTestId("composer-format-pill"));
const track = () => screen.getByTestId("composer-language-track");
const rowWords = () => Array.from(track().querySelectorAll("button"), (b) => b.textContent);

describe("FormatPill", () => {
  it("shows only what is set, one word while nothing is, and names every field", () => {
    const { rerender } = renderWithProviders(<FormatPill value={none} choices={choices} onChange={vi.fn()} />);
    expect(screen.getByTestId("composer-format-pill")).toHaveTextContent(/^Auto$/);
    const look = screen.getByTestId("composer-format-pill").className;
    rerender(<FormatPill value={{ postType: choices.postTypes[0], length: null, language: choices.languages[0], model }} choices={choices} onChange={vi.fn()} />);
    expect(screen.getByTestId("composer-format-pill")).toHaveTextContent(/^Thread · EN$/);
    // Its words alone say it, like the model pill: no colour.
    expect(screen.getByTestId("composer-format-pill").className).toBe(look);
    expect(screen.getByTestId("composer-format-pill")).toHaveAccessibleName(
      "Post settings: Post format: Thread · Length: Auto · Language: EN",
    );
  });

  it("shows only the fields it is given, never the model, which has its own pill (the Post assistant: language)", async () => {
    renderWithProviders(<FormatPill value={none} choices={choices} onChange={vi.fn()} fields={["language", "model"]} />);
    await open();
    expect(screen.queryByText("Post format")).not.toBeInTheDocument();
    expect(screen.queryByText("Length")).not.toBeInTheDocument();
    expect(screen.queryByText("Model")).not.toBeInTheDocument();
    expect(screen.getByText("Language")).toBeInTheDocument();
  });

  it("caps its popover to the available height and scrolls inside", async () => {
    renderWithProviders(<FormatPill value={none} choices={choices} onChange={vi.fn()} />);
    await open();
    const content = screen.getByText("Length").closest("[data-slot=popover-content]");
    expect(content?.className).toContain("max-h-[var(--radix-popover-content-available-height)]");
    expect(content?.className).toContain("overflow-y-auto");
  });

  it("says what each format is, and the network a length is named after", async () => {
    const full: StudioFormatChoices = {
      ...choices,
      postTypes: [{ slug: "one_liner", name: "One-Liner" }, { slug: "thread", name: "Thread" }, { slug: "new_kind", name: "New kind" }],
      lengths: [{ slug: "280", name: "280 (X)", short: "280" }, { slug: "1000", name: "1,000 characters", short: "1000" }],
    };
    renderWithProviders(<FormatPill value={none} choices={full} onChange={vi.fn()} />);
    await open();
    const formats = screen.getByRole("radiogroup", { name: "Post format" });
    expect(within(formats).getByRole("radio", { name: "Thread" })).toHaveAccessibleDescription("2–5 connected posts");
    expect(within(formats).getByRole("radio", { name: "Auto" })).toHaveAccessibleDescription("Postory picks the format");
    // A format added later shows its name alone.
    expect(within(formats).getByRole("radio", { name: "New kind" })).not.toHaveAccessibleDescription();
    expect(screen.getByRole("radio", { name: "280 (X)" })).toHaveTextContent(/^280$/);
    expect(screen.getByRole("radio", { name: "1,000 characters" })).toHaveTextContent(/^1,000$/);
  });

  it("picks with one Tab stop a track: Auto clears, arrows move and choose", async () => {
    const onChange = vi.fn();
    const many: StudioFormatChoices = { ...choices, lengths: [{ slug: "short", name: "Short" }, { slug: "long", name: "Long" }] };
    renderWithProviders(<FormatPill value={{ ...none, length: many.lengths[0] }} choices={many} onChange={onChange} />);
    await open();
    const lengths = screen.getByRole("radiogroup", { name: "Length" });
    expect(within(lengths).getByRole("radio", { name: "Short" })).toHaveAttribute("aria-checked", "true");
    await userEvent.click(within(lengths).getByRole("radio", { name: "Auto" }));
    expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ length: null }));
    // A chat that wrote a thread still picks its Format per turn.
    const formats = within(screen.getByRole("radiogroup", { name: "Post format" })).getAllByRole("radio");
    for (const radio of formats) expect(radio).toBeEnabled();
    expect(formats.filter((radio) => radio.tabIndex === 0)).toHaveLength(1);
    formats[0].focus();
    await userEvent.keyboard("{ArrowRight}");
    expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ postType: many.postTypes[0] }));
    expect(formats[1]).toHaveFocus();
  });

  it("toggles several languages up to the cap, Auto clearing them", async () => {
    renderWithProviders(<Languages start={["en", "es"]} max={2} />);
    expect(screen.getByTestId("composer-format-pill")).toHaveTextContent("EN+ES");
    await open();
    expect(screen.getByRole("checkbox", { name: "English" })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("checkbox", { name: "German" })).toBeDisabled();
    await userEvent.click(screen.getByRole("checkbox", { name: "Spanish" }));
    expect(screen.getByRole("checkbox", { name: "German" })).toBeEnabled();
    await userEvent.click(within(track()).getByRole("button", { name: "Auto" }));
    expect(screen.getByTestId("composer-format-pill")).toHaveTextContent(/^Auto$/);
  });

  // One row, English, Spanish, French, German, then All; no Ukrainian, no second row.
  it("keeps the languages one row, a choice made in All shown on All itself", async () => {
    renderWithProviders(<Languages />);
    await open();
    expect(rowWords()).toEqual(["Auto", "English", "Spanish", "French", "German", "All"]);
    expect(track().style.gridTemplateColumns).toBe("repeat(6, minmax(0, 1fr))");
    const all = screen.getByTestId("composer-language-all");
    expect(all).toHaveAccessibleName("All languages");
    await userEvent.click(all);
    const search = screen.getByRole("searchbox", { name: "Search languages" });
    expect(search).toHaveFocus();
    await userEvent.type(search, "pol");
    await userEvent.click(screen.getByRole("checkbox", { name: "Polish" }));
    await userEvent.click(screen.getByTestId("composer-language-fewer"));
    expect(screen.getByTestId("composer-language-all")).toHaveFocus();
    expect(rowWords()).toEqual(["Auto", "English", "Spanish", "French", "German", "Polish"]);
    expect(screen.getByTestId("composer-language-all")).toHaveAttribute("data-state", "on");
    expect(screen.getByTestId("composer-language-all")).toHaveAccessibleName("All languages, chosen: Polish");

    for (const name of ["Ukrainian", "Italian", "Chinese"]) {
      await userEvent.click(screen.getByTestId("composer-language-all"));
      await userEvent.click(screen.getByRole("checkbox", { name }));
      await userEvent.click(screen.getByTestId("composer-language-fewer"));
    }
    await userEvent.click(screen.getByRole("checkbox", { name: "German" }));
    expect(rowWords()).toEqual(["Auto", "English", "Spanish", "French", "German", "All · 4"]);
    expect(screen.getByTestId("composer-format-pill")).toHaveTextContent("PL +4");
    // Five chosen: no sixth.
    expect(screen.getByRole("checkbox", { name: "English" })).toBeDisabled();
  });

  it("finds no language for other words, and Escape clears the search before it closes the panel", async () => {
    renderWithProviders(<Languages />);
    await open();
    await userEvent.click(screen.getByTestId("composer-language-all"));
    await userEvent.type(screen.getByRole("searchbox", { name: "Search languages" }), "zzz");
    expect(screen.getByRole("status")).toHaveTextContent("No language matches “zzz”");
    await userEvent.keyboard("{Escape}");
    expect(screen.getByRole("checkbox", { name: "Italian" })).toBeInTheDocument();
  });

  it("opens as a bottom sheet on a phone", async () => {
    renderWithProviders(
      <IsMobileOverrideProvider value>
        <FormatPill value={none} choices={choices} onChange={vi.fn()} />
      </IsMobileOverrideProvider>,
    );
    await open();
    const sheet = await screen.findByRole("dialog");
    expect(sheet).toHaveAttribute("data-variant", "sheet");
    expect(screen.getByRole("heading", { name: "Post settings" })).toBeInTheDocument();
    expect(screen.getByRole("radiogroup", { name: "Length" })).toBeInTheDocument();
  });
});
