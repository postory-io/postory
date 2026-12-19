import { createIntl } from "react-intl";
import { describe, expect, it } from "vitest";

import { metaProblemOf } from "@/components/connectors/meta/useMetaCallback";
import { ApiError } from "@/services/api";

const en = createIntl({ locale: "en", messages: {} });

const refusal = (status: number, body: Record<string, unknown>) =>
  new ApiError(status, typeof body.detail === "string" ? body.detail : body, { body });

describe("metaProblemOf — a Meta refusal as the panel it shows", () => {
  it("declined permissions name the missing ones", () => {
    expect(
      metaProblemOf(
        refusal(400, { detail: "Permissions declined", code: "meta_permissions_declined", missing: ["pages_show_list"] }),
        en,
      ),
    ).toEqual({ code: "permissions_declined", missing: ["pages_show_list"] });
  });

  it("each named code has its own panel", () => {
    expect(metaProblemOf(refusal(400, { detail: "x", code: "meta_state_invalid" }), en)).toEqual({ code: "state_invalid" });
    expect(metaProblemOf(refusal(400, { detail: "x", code: "meta_not_professional" }), en)).toEqual({
      code: "not_professional",
    });
    expect(metaProblemOf(refusal(403, { detail: "x", code: "network_not_available" }), en)).toEqual({ code: "not_available" });
  });

  it("an unnamed 4xx keeps the server's words; a 5xx or a thrown non-API error says only that it failed", () => {
    expect(metaProblemOf(refusal(400, { detail: "Meta is unreachable" }), en)).toEqual({
      code: "failed",
      detail: "Meta is unreachable",
    });
    expect(metaProblemOf(refusal(502, { detail: "Bad gateway" }), en)).toEqual({ code: "failed", detail: undefined });
    expect(metaProblemOf(new Error("boom"), en)).toEqual({ code: "failed" });
  });
});
