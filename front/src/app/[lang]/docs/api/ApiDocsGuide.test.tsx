/**
 * `mode: now` publishes in the call. Its optional preview (`confirm: false`)
 * continues on the draft's own publish route: POST /posts saves a new draft on
 * every call, so resending the request would make a second post.
 */
import { describe, expect, it } from "vitest";

import { renderWithProviders, screen } from "@/test/render";

import { IdempotencyGuide, PostModesGuide } from "./ApiDocsGuide";
import { RateLimitsGuide } from "./ApiDocsLimits";
import { REFERENCE } from "./apiDocs";

describe("PostModesGuide", () => {
  it("publishes in the call, and continues a preview on its draft's publish route", () => {
    renderWithProviders(<PostModesGuide />);
    const now = screen.getByTestId("docs-api-mode-now");
    expect(now).toHaveTextContent("POST /api/v1/drafts/{post_id}/publish");
    expect(now).toHaveTextContent("publishes it in this call");
    expect(screen.getByTestId("docs-api-mode-now-answer")).toHaveTextContent('"status": "success"');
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
