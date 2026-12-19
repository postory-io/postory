/**
 * The channel card's Account data line: how many posts, when
 * the data was last refreshed, the live refresh, and why the last one failed —
 * `GET /api/accounts`' digest carries `last_error_code` and
 * `last_error_message` beside `last_status`.
 */
import { describe, expect, it } from "vitest";

import { renderWithProviders, screen } from "@/test/render";
import type { ConnectorDataSummary } from "@/types/accountData";

import { ConnectorDataLine } from "./ConnectorDataLine";

function summary(overrides: Partial<ConnectorDataSummary> = {}): ConnectorDataSummary {
  return {
    posts: 312,
    replies: 128,
    last_updated_at: null,
    refreshed_at: "2026-11-21T12:32:00Z",
    active_run: null,
    last_status: "failed",
    ...overrides,
  };
}

describe("ConnectorDataLine", () => {
  it("says the post count and the exact refresh time", () => {
    renderWithProviders(<ConnectorDataLine summary={summary({ last_status: "completed" })} />);
    const line = screen.getByTestId("connector-data-line");
    expect(line).toHaveAttribute("data-state", "idle");
    expect(line.textContent).toMatch(/^312 posts · Data refreshed Nov 21, \d{1,2}:32/);
  });

  it("dates posts held from an import by that run, not \"never refreshed\"", () => {
    renderWithProviders(
      <ConnectorDataLine
        summary={summary({ posts: 175, refreshed_at: null, data_from: "2026-10-02T09:00:00Z", last_status: "completed" })}
      />,
    );
    expect(screen.getByTestId("connector-data-line").textContent).toMatch(/^175 posts · Data from Oct 2/);
  });

  it("says there is no data yet for a channel never refreshed", () => {
    renderWithProviders(
      <ConnectorDataLine summary={summary({ posts: 0, refreshed_at: null, last_status: null })} />,
    );
    const line = screen.getByTestId("connector-data-line");
    expect(line).toHaveAttribute("data-state", "empty");
    expect(line).toHaveTextContent(/^No data yet$/);
  });

  it("shows a running refresh", () => {
    renderWithProviders(
      <ConnectorDataLine summary={summary({ active_run: { id: "r", kind: "refresh", pct: 10 } })} />,
    );
    const line = screen.getByTestId("connector-data-line");
    expect(line).toHaveAttribute("data-state", "running");
    expect(line).toHaveTextContent("Refreshing data");
  });

  it("says why the last refresh failed, not only that it did", () => {
    renderWithProviders(<ConnectorDataLine summary={summary({ last_error_code: "fetch_failed" })} />);
    const line = screen.getByTestId("connector-data-line");
    expect(line).toHaveAttribute("data-state", "failed");
    expect(line).toHaveTextContent("Last refresh failed · The platform did not return the data");
    // The counts stay: a failed run does not erase the data behind it.
    expect(line).toHaveTextContent("312 posts");
  });

  it("uses the server's own sentence for a code we have no words for", () => {
    renderWithProviders(
      <ConnectorDataLine
        summary={summary({
          last_error_code: "brand_new_code",
          last_error_message: "X returned nothing for this account.",
        })}
      />,
    );
    const line = screen.getByTestId("connector-data-line");
    expect(line).toHaveTextContent("X returned nothing for this account.");
    expect(line.textContent).not.toContain("brand_new_code");
  });

  it("says nothing about a failure that did not happen", () => {
    renderWithProviders(
      <ConnectorDataLine summary={summary({ last_status: "completed", last_error_code: "fetch_failed" })} />,
    );
    const line = screen.getByTestId("connector-data-line");
    expect(line).toHaveAttribute("data-state", "idle");
    expect(line.textContent).not.toContain("did not return");
  });
});
