/**
 * Activity rows: what the call acted on and what it cost.
 *
 * A row that touched a Postory post/draft goes straight to it, and the credit
 * figures the import and publish tools write into `metadata` are read on the
 * row rather than only inside the expanded details.
 *
 * `listMcpActivity` is mocked rather than served over MSW: these assertions are
 * about the row, not about the request the panel builds.
 */
import { screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithProviders } from "@/test/render";
import { listMcpActivity } from "@/services/mcp";
import type { components } from "@/types/api.generated";

import { McpActivityPanel } from "./McpActivityPanel";

// Hoisted above the imports by vitest, so the panel and this file both get it.
vi.mock("@/services/mcp", () => ({ listMcpActivity: vi.fn() }));

const mocked = vi.mocked(listMcpActivity);

type Event = components["schemas"]["McpActivityEvent"];

function event(overrides: Partial<Event> = {}): Event {
  return {
    id: "1",
    tool: "create_draft",
    tool_class: "DRAFTS",
    status: "ok",
    created_at: "2026-09-18T10:00:00Z",
    latency_ms: 120,
    client_id: "c1",
    client_name: "Claude",
    metadata: {},
    ...overrides,
  };
}

function respond(events: Event[]) {
  mocked.mockResolvedValue({
    events,
    apps: [],
    tools: [],
    next_cursor: null,
    retention_days: 180,
  });
}

describe("McpActivityPanel rows", () => {
  beforeEach(() => mocked.mockReset());

  it("links a row that touched a post or draft to it", async () => {
    respond([event({ target_post_id: "p-42" })]);
    renderWithProviders(<McpActivityPanel />);

    const link = await screen.findByTestId("mcp-activity-draft");
    expect(link).toHaveAttribute("href", "/calendar?view=list&focus=p-42");
  });

  it("shows no draft link on a row that touched nothing", async () => {
    respond([event()]);
    renderWithProviders(<McpActivityPanel />);

    await waitFor(() => expect(screen.getByText("create_draft")).toBeInTheDocument());
    expect(screen.queryByTestId("mcp-activity-draft")).toBeNull();
  });



  it("ignores a non-numeric credits value rather than printing 1 credits", async () => {
    respond([event({ metadata: { credits: true } })]);
    renderWithProviders(<McpActivityPanel />);

    await waitFor(() => expect(screen.getByText("create_draft")).toBeInTheDocument());
    expect(screen.queryByTestId("mcp-activity-credits")).toBeNull();
  });
});
