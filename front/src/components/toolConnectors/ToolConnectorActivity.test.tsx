/**
 * Settings → Connectors → Activity: a call whose approval card ended shows that end,
 * never "Waiting" (a denied call read "Write / Waiting / You denied").
 */
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { makeUser } from "@/test/factories/user";
import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { screen } from "@/test/render";
import { renderWith } from "@/test/render/providers";

import { ToolConnectorActivity } from "./ToolConnectorActivity";

const call = (id: string, status: string, decision: string | null, error_code: string | null = null) => ({
  type: "call", id, connection_id: "c1", connection_name: "Notion", tool: `tool_${id}`, kind: "write",
  decision, status, duration_ms: null, error_code, detail: null, created_at: "2026-12-02T10:00:00Z",
});

describe("ToolConnectorActivity", () => {
  it("shows each call's end: denied, expired, approved, failed, unknown; only an open card waits", async () => {
    server.use(http.get(api("/api/tool-connectors/activity"), () => HttpResponse.json({
      items: [
        call("denied", "denied", "denied"),
        call("expired", "expired", "expired", "approval_expired"),
        call("approved", "approved", "approved"),
        call("tool_error", "tool_error", "auto", "tool_error"),
        call("unknown", "outcome_unknown", "approved", "outcome_unknown"),
        call("open", "needs_approval", "pending", "needs_approval"),
      ],
      next_offset: null,
    })));
    renderWith(<ToolConnectorActivity />, { auth: { user: makeUser() } });
    const rows = await screen.findAllByTestId("tool-connectors-activity-row");
    const chip = (tool: string) => rows.find((r) => r.textContent?.includes(tool))?.textContent ?? "";
    expect(chip("tool_denied")).toContain("Denied");
    expect(chip("tool_denied")).not.toContain("Waiting");
    expect(chip("tool_expired")).toContain("Expired");
    expect(chip("tool_approved")).toContain("Approved");
    expect(chip("tool_tool_error")).toContain("Failed");
    expect(chip("tool_unknown")).toContain("Result unknown");
    expect(chip("tool_open")).toContain("Waiting");
  });
});
