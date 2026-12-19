import { describe, expect, it } from "vitest";

import { connectorNeedsReconnect } from "./connectorStatus";

describe("connectorNeedsReconnect", () => {
  it.each(["expired", "refresh_failed", "revoked"] as const)(
    "rejects a %s token",
    (token_status) => {
      expect(connectorNeedsReconnect({ token_status })).toBe(true);
    },
  );

  it("preserves legacy connectors whose token status is absent", () => {
    expect(connectorNeedsReconnect({})).toBe(false);
    expect(connectorNeedsReconnect({ token_status: "valid" })).toBe(false);
  });
});
