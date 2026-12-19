/**
 * The limits card quotes the server's own numbers or says nothing: a guessed
 * figure on this page would be read as a promise about what an AI app may do.
 */
import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderWithProviders } from "@/test/render";

import { McpLimitsCard } from "./McpLimitsCard";

describe("McpLimitsCard", () => {
  it("states the pacing the server enforces, both lanes", () => {
    renderWithProviders(
      <McpLimitsCard
        limits={{
          gap_minutes: 10,
          daily_cap: 30,
          bulk_max: 10,
          reply_gap_minutes: 1,
          reply_daily_cap: 50,
        }}
      />
    );

    const card = screen.getByTestId("mcp-limits");
    expect(card).toHaveTextContent(
      "Posts from AI agents: at least 10 min apart · up to 30 per channel per day · up to 10 in one batch."
    );
    expect(card).toHaveTextContent(
      "Replies from AI agents: at least 1 min apart · up to 50 per channel per day, counted separately from posts."
    );
  });

  /**
   * The reply fields are as optional as every other field in `McpLimits`, so a
   * browser on a server from before the reply lane shipped must still get the
   * post sentence — not an empty card, and not a reply sentence with holes.
   */
  it("keeps the post sentence when a server sends no reply limits", () => {
    renderWithProviders(
      <McpLimitsCard limits={{ gap_minutes: 10, daily_cap: 30, bulk_max: 10 }} />
    );

    const card = screen.getByTestId("mcp-limits");
    expect(card).toHaveTextContent("Posts from AI agents: at least 10 min apart");
    expect(card).not.toHaveTextContent("Replies from AI agents");
  });

  it("renders nothing without limits", () => {
    renderWithProviders(<McpLimitsCard />);
    expect(screen.queryByTestId("mcp-limits")).toBeNull();
  });

  it("renders nothing rather than a half-sentence when a number is missing", () => {
    renderWithProviders(
      <McpLimitsCard limits={{ gap_minutes: 10, reply_gap_minutes: 1 }} />
    );
    expect(screen.queryByTestId("mcp-limits")).toBeNull();
  });
});
