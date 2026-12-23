/**
 * The `now` mode's continuation (a review finding): POST /posts saves a new
 * draft on every call, so after a preview the guide sends the client to the
 * draft's own publish route, never to resending the request with confirm.
 */
import { describe, expect, it } from "vitest";

import { renderWithProviders, screen } from "@/test/render";

import { IdempotencyGuide, PostModesGuide } from "./ApiDocsGuide";
import { RateLimitsGuide } from "./ApiDocsLimits";
import { REFERENCE } from "./apiDocs";

describe("PostModesGuide", () => {
  it("continues a previewed post on its draft's publish route, not a second POST /posts", () => {
    renderWithProviders(<PostModesGuide />);
    const now = screen.getByTestId("docs-api-mode-now");
    expect(now).toHaveTextContent("POST /api/v1/drafts/{post_id}/publish");
    expect(now).toHaveTextContent("never by sending the request again");
    expect(now).not.toHaveTextContent(/send the same request/);
  });
});

describe("IdempotencyGuide", () => {
  it("sends the reader to the reference for the endpoints that take the header, with no list of its own to go stale", () => {
    renderWithProviders(<IdempotencyGuide />);
    expect(screen.getByRole("link", { name: "API reference" })).toHaveAttribute("href", expect.stringMatching(/\/docs\/api\/reference$/));
    expect(document.body).not.toHaveTextContent("/webhooks and /media");
  });
});

describe("RateLimitsGuide", () => {
  it("lists the publishing limit, which no operation carries as its own class", () => {
    renderWithProviders(<RateLimitsGuide limits={REFERENCE.rate_limits} />);
    expect(screen.getByText("Publishes, schedules and replies").closest("tr")).toHaveTextContent("100");
  });
});
