/**
 * The settings panel's tracks: a single select is a radiogroup whose arrows move
 * and select (skipping disabled options), one Tab stop; badges and hints name the
 * option; ratio tiles draw their shape; a section's label names its track.
 */
import { describe, expect, it, vi } from "vitest";

import { renderWithProviders, screen, userEvent } from "@/test/render";

import { RatioTiles, SegmentGroup, SettingsSection } from ".";

const options = [
  { value: "2k", label: "2K HD" },
  { value: "4k", label: "4K UHD", badge: "VIP", disabled: true },
  { value: "8k", label: "8K UHD", hint: "slow" },
];

describe("SegmentGroup", () => {
  it("is a radiogroup named by its section, one Tab stop, arrows skip disabled options", async () => {
    const onChange = vi.fn();
    renderWithProviders(
      <SettingsSection label="Resolution">
        <SegmentGroup options={options} value="2k" onChange={onChange} />
      </SettingsSection>,
    );
    expect(screen.getByRole("radiogroup", { name: "Resolution" })).toBeInTheDocument();
    const radios = screen.getAllByRole("radio");
    expect(radios.map((r) => r.tabIndex)).toEqual([0, -1, -1]);
    expect(screen.getByRole("radio", { name: "4K UHD (VIP)" })).toBeDisabled();
    await userEvent.tab();
    expect(radios[0]).toHaveFocus();
    await userEvent.keyboard("{ArrowRight}");
    expect(screen.getByRole("radio", { name: "8K UHD, slow" })).toHaveFocus();
    expect(onChange).toHaveBeenLastCalledWith("8k");
    await userEvent.keyboard("{Home}");
    expect(onChange).toHaveBeenLastCalledWith("2k");
  });
});

describe("RatioTiles", () => {
  it("draws a shape tile per ratio and selects by click", async () => {
    const onChange = vi.fn();
    renderWithProviders(
      <RatioTiles
        aria-label="Ratio"
        options={[{ value: "auto", label: "Auto", ratio: null }, { value: "16:9", label: "16:9", ratio: [16, 9] }]}
        value="auto"
        onChange={onChange}
      />,
    );
    const tile = screen.getByRole("radio", { name: "16:9" });
    expect(tile.querySelector("svg")).not.toBeNull();
    await userEvent.click(tile);
    expect(onChange).toHaveBeenCalledWith("16:9");
  });
});
