import { renderWithProviders as render } from "@/test/render";
import { describe, expect, it } from "vitest";

import { PLATFORMS } from "@/lib/platformNames";

import { NeutralPlatformBadge, PlatformBadge } from "./platform-badge";

function badgeOf(container: HTMLElement): HTMLElement | null {
  return container.querySelector<HTMLElement>("span[data-platform]");
}

describe("PlatformBadge", () => {
  it("renders nothing for an unknown or missing platform", () => {
    for (const platform of [null, undefined, "", "myspace", "constructor"]) {
      const { container } = render(
        <PlatformBadge platform={platform} size={20} />,
      );
      expect(badgeOf(container)).toBeNull();
    }
  });

  it.each([
    ["bluesky", "bg-[#0560FF]", "text-white"],
    ["x", "bg-black dark:bg-white", "text-white dark:text-black"],
    ["x-premium", "bg-black dark:bg-white", "text-white dark:text-black"],
    ["threads", "bg-black dark:bg-white", "text-white dark:text-black"],
    ["facebook", "bg-[#0866FF]", "text-white"],
    ["linkedin", "bg-[#0A66C2]", "text-white"],
    ["instagram", "bg-[radial-gradient(circle_at_30%_107%,#fdf497_0%,#fd5949_45%,#d6249f_60%,#285aeb_90%)]", "text-white"],
    ["telegram", "from-[#2AABEE]", "text-white"],
    ["tiktok", "bg-black", "text-white"],
    ["pinterest", "bg-[#E60023]", "text-white"],
  ])("paints the %s badge in its brand colors", (platform, background, color) => {
    const { container } = render(<PlatformBadge platform={platform} size={20} />);
    const badge = badgeOf(container)!;
    expect(badge).toHaveClass(background, color);
    expect(badge.querySelector("svg")!.style.color).toBe("inherit");
  });

  it("draws the youtube badge as a red disc without a ring", () => {
    const { container } = render(<PlatformBadge platform="youtube" size={24} />);
    expect(badgeOf(container)).toHaveClass("bg-[#FF0033]", "text-white");
    expect(badgeOf(container)!.className).not.toMatch(/ring/);
  });

  it("never draws the youtube icon under the 12px YouTube asks for", () => {
    for (const [size, iconSize] of [[11, 7], [14, 8], [16, 12], [20, 12], [24, 16], [32, 16], [48, 32]]) {
      const { container } = render(<PlatformBadge platform="youtube" size={size} iconSize={iconSize} />);
      const svg = badgeOf(container)!.querySelector("svg")!;
      const [, , , boxHeight] = svg.getAttribute("viewBox")!.split(" ").map(Number);
      // The disc's glyph is 14 of its 24 units tall; the small-use icon fills its box.
      const mark = parseFloat(svg.style.height) * (boxHeight === 24 ? 14 / 24 : 1);
      expect(mark).toBeGreaterThanOrEqual(12);
    }
  });

  it("draws the youtube mark as Google's icon with the triangle knocked out", () => {
    const { container } = render(<PlatformBadge platform="youtube" size={32} />);
    const svg = badgeOf(container)!.querySelector("svg")!;
    expect(svg.getAttribute("viewBox")).toBe("0 0 24 24");
    expect(svg.querySelector("path")).toHaveAttribute("fill-rule", "evenodd");
    expect(svg.style.width).toBe("21px");
  });

  it("has a mark for every network of the catalog", () => {
    for (const platform of Object.keys(PLATFORMS)) {
      const { container } = render(<PlatformBadge platform={platform} size={20} />);
      expect(badgeOf(container)).toHaveAttribute("data-platform", platform);
    }
  });

  it("draws its fallback for a network it has no mark for", () => {
    const { container } = render(
      <PlatformBadge platform="myspace" size={20} fallback={<NeutralPlatformBadge size={20} />} />,
    );
    expect(badgeOf(container)).toHaveAttribute("data-platform", "unknown");
  });

  it("sizes the disc and glyph independently", () => {
    const { container } = render(
      <PlatformBadge platform="bluesky" size={18} iconSize={11} />,
    );
    const badge = badgeOf(container)!;
    expect(badge.style.width).toBe("18px");
    expect(badge.querySelector("svg")!.style.width).toBe("11px");
  });
});
