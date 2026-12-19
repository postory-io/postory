/**
 * `LimitNoticeBubble` is the OFFER half of the send-failure fork: a 429/403
 * carrying a structured limit body renders this instead of the red "Failed to
 * send". If it throws, renders `Invalid Date`, or loses the buy-credits CTA, a
 * blocked user sees a broken chat instead of a way to keep going.
 *
 */
import { IntlProvider } from "react-intl";
import { describe, expect, it, vi } from "vitest";

import { limitDetail } from "@/test/factories/billing";
import { renderWithProviders, screen, userEvent } from "@/test/render";
import { describeInTz, zonedParts } from "@/test/support/time";

import { CreditReturnScope } from "@/components/billing/CreditReturnScope";

import { LimitNoticeBubble } from "./LimitNoticeBubble";

const openBuyCredits = vi.fn();
const openStartNow = vi.fn();
vi.mock("@/components/billing/BillingLimitProvider", async () =>
  (await import("@/test/fakes/billing")).billingProviderMock(() => ({ openBuyCredits, openStartNow })));

const RESET_AT = "2026-08-01T00:00:00Z";

describe("LimitNoticeBubble", () => {
  it("names the metric, the counts and the reset day so the user knows what ran out and when it returns", () => {
    renderWithProviders(
      <LimitNoticeBubble
        detail={limitDetail({
          metric: "credits",
          current: 10,
          limit: 10,
          reset_at: RESET_AT,
          upgrade_message: undefined,
        })}
      />,
    );

    // "credits" is mapped to a human noun; the raw metric must not leak.
    expect(
      screen.getByText("You've run out of credits."),
    ).toBeInTheDocument();
    expect(screen.getByText("10 / 10 credits used")).toBeInTheDocument();
    expect(screen.getByText("Resets Aug 1, 2026")).toBeInTheDocument();
  });

  it("formats reset_at on its UTC day, not the viewer's, so a period boundary never reads a day early", () => {
    renderWithProviders(
      <LimitNoticeBubble detail={limitDetail({ reset_at: RESET_AT })} />,
    );

    // Zone-explicit expectation: the label must describe the UTC calendar day
    // of the boundary regardless of where this process runs.
    const utc = zonedParts(RESET_AT, "UTC");
    expect(utc).toMatchObject({ year: 2026, month: 8, day: 1 });
    expect(screen.getByText("Resets Aug 1, 2026")).toBeInTheDocument();
  });

  it("de: the reset date follows the app language, still on its UTC day", () => {
    const { container } = renderWithProviders(
      <IntlProvider locale="de" defaultLocale="en" messages={{}} onError={() => {}}>
        <LimitNoticeBubble detail={limitDetail({ reset_at: RESET_AT })} />
      </IntlProvider>,
    );
    const deDate = new Intl.DateTimeFormat("de", {
      timeZone: "UTC",
      month: "short",
      day: "numeric",
      year: "numeric",
    }).format(new Date(RESET_AT));
    expect(container.textContent).toContain(deDate);
    expect(container.textContent).not.toContain("Aug 1, 2026");
  });

  it("en: the credits meter keeps two decimals and groups thousands", () => {
    renderWithProviders(
      <>
        <LimitNoticeBubble
          detail={limitDetail({ metric: "credits", current: 149.99, limit: 149.99, upgrade_message: undefined })}
        />
        <LimitNoticeBubble
          detail={limitDetail({ metric: "credits", current: 1850, limit: 1850, upgrade_message: undefined })}
        />
      </>,
    );
    expect(screen.getByText("149.99 / 149.99 credits used")).toBeInTheDocument();
    expect(screen.getByText("1,850 / 1,850 credits used")).toBeInTheDocument();
  });







  it("humanises an unmapped metric so a new backend metric reads as words, not an identifier", () => {
    renderWithProviders(
      <LimitNoticeBubble
        detail={limitDetail({
          metric: "content_calendar",
          upgrade_message: undefined,
          current: undefined,
          limit: undefined,
          reset_at: null,
        })}
      />,
    );

    expect(
      screen.getByText("You've run out of content calendar."),
    ).toBeInTheDocument();
  });



  it("prefers the backend's upgrade_message over the generated sentence", () => {
    renderWithProviders(
      <LimitNoticeBubble
        detail={limitDetail({ upgrade_message: "Upgrade to Pro for 10x credits." })}
      />,
    );

    expect(screen.getByText("Upgrade to Pro for 10x credits.")).toBeInTheDocument();
    expect(screen.queryByText(/You've run out of/)).not.toBeInTheDocument();
  });


});

/**
 * The `timeZone: "UTC"` guard can only be PROVEN wrong from a non-UTC process:
 * the container runs UTC, where a missing guard produces the same string.
 * Run with `TZ=America/Los_Angeles npx vitest run`
 * to actually execute this.
 */
describeInTz("America/Los_Angeles")("LimitNoticeBubble under a behind-UTC viewer", () => {
  it("still shows the UTC day for a UTC-midnight reset (a local format would say Jul 31)", () => {
    renderWithProviders(
      <LimitNoticeBubble detail={limitDetail({ reset_at: RESET_AT })} />,
    );

    expect(screen.getByText("Resets Aug 1, 2026")).toBeInTheDocument();
    expect(screen.queryByText("Resets Jul 31, 2026")).not.toBeInTheDocument();
  });
});
