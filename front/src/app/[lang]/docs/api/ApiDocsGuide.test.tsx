/**
 * The `now` mode's continuation (a review finding): POST /posts saves a new
 * draft on every call, so after a preview the guide sends the client to the
 * draft's own publish route, never to resending the request with confirm.
 */
import { describe, expect, it } from "vitest";

import { renderWithProviders, screen } from "@/test/render";

import { PostModesGuide } from "./ApiDocsGuide";

describe("PostModesGuide", () => {
  it("continues a previewed post on its draft's publish route, not a second POST /posts", () => {
    renderWithProviders(<PostModesGuide />);
    const now = screen.getByTestId("docs-api-mode-now");
    expect(now).toHaveTextContent("POST /api/v1/drafts/{post_id}/publish");
    expect(now).toHaveTextContent("never by sending the request again");
    expect(now).not.toHaveTextContent(/send the same request/);
  });
});
