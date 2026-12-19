import { describe, expect, it, vi } from "vitest";

import { renderWithProviders, screen, userEvent } from "@/test/render";

import { OnboardingProgressRing } from "./OnboardingProgressRing";

// One name for the journey in the header, whether it is on Home or hidden.
describe("the header Setup pill", () => {
  it("reads Setup with the steps left while the journey is active", async () => {
    const onClick = vi.fn();
    renderWithProviders(<OnboardingProgressRing completed={1} total={4} onClick={onClick} />);

    const pill = screen.getByRole("button", { name: "Setup: 1 of 4 steps done" });
    expect(pill).toHaveAttribute("data-variant", "active");
    expect(pill).toHaveTextContent("Setup3");
    expect(pill).not.toHaveTextContent("Quick start");
    await userEvent.click(pill);
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it("reads a quiet Setup · n/total once hidden from Home", () => {
    renderWithProviders(<OnboardingProgressRing completed={2} total={5} compact expanded onClick={() => {}} />);

    const pill = screen.getByTestId("onboarding-setup-trigger");
    expect(pill).toHaveAttribute("data-variant", "hidden");
    expect(pill).toHaveAccessibleName("Setup: 2 of 5 steps done");
    expect(pill).toHaveTextContent("Setup· 2/5");
    expect(pill).toHaveAttribute("aria-expanded", "true");
  });
});
