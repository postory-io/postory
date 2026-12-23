/**
 * The "Waiting for your approval" banner.
 *
 * What is actually being guarded here: the banner never shows post text (the
 * payload has none), a self-declared `client_name` is plain capped text, a row
 * whose ten minutes are up removes itself rather than offering a Review button
 * that can only land on "expired", and the poll leaves a hidden tab alone.
 */
import { act, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { renderWithProviders } from "@/test/render";
import { listPendingApprovals, type McpPendingApproval } from "@/services/mcp";
import { NOTIFICATIONS_CHANGED_EVENT } from "@/types/notification";

import { McpPendingApprovals } from "./McpPendingApprovals";

// Hoisted above the imports by vitest, so the banner and this file share it.
vi.mock("@/services/mcp", () => ({ listPendingApprovals: vi.fn() }));

const mocked = vi.mocked(listPendingApprovals);

function item(overrides: Partial<McpPendingApproval> = {}): McpPendingApproval {
  return {
    proposal_id: "p1",
    client_name: "Claude",
    kind: "publish",
    count: 1,
    account_label: "@janet · X",
    expires_at: new Date(Date.now() + 605_000).toISOString(),
    ...overrides,
  };
}

function respond(items: McpPendingApproval[]) {
  mocked.mockResolvedValue({ items });
}

afterEach(() => {
  vi.useRealTimers();
});

describe("McpPendingApprovals", () => {
  it("renders nothing with nothing waiting", async () => {
    respond([]);
    renderWithProviders(<McpPendingApprovals />);

    await waitFor(() => expect(mocked).toHaveBeenCalledTimes(1));
    expect(screen.queryByTestId("mcp-pending-approvals")).toBeNull();
  });

  it("says what each kind is waiting for, and links to that proposal", async () => {
    // `bulk` is an `answer_replies` reply batch: nothing is
    // scheduled through an approval, so it must never read as scheduling.
    respond([item(), item({ proposal_id: "p3", kind: "bulk", count: 3 })]);
    renderWithProviders(<McpPendingApprovals />);

    await screen.findByTestId("mcp-pending-approvals");
    expect(
      screen.getByText("Claude wants to publish a post to @janet · X now")
    ).toBeInTheDocument();
    expect(
      screen.getByText("Claude wants to send 3 replies from @janet · X")
    ).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: "Review" })[1]).toHaveAttribute(
      "href",
      "/ai-apps/approve?proposal=p3"
    );
  });

  it("names an app that declared no name, and an account it could not name", async () => {
    respond([item({ client_name: null, account_label: null })]);
    renderWithProviders(<McpPendingApprovals />);

    expect(
      await screen.findByText("An AI agent wants to publish a post to your channel now")
    ).toBeInTheDocument();
  });

  it("names a key as one, never as an AI app", async () => {
    respond([item({ client_name: "API key · n8n", client_kind: "api_key", client_label: "n8n" })]);
    renderWithProviders(<McpPendingApprovals />);

    expect(
      await screen.findByText("API key · n8n wants to publish a post to @janet · X now")
    ).toBeInTheDocument();
  });

  // `client_name` is whatever the app registered itself as: it is rendered as
  // text, never as markup or a logo, and it cannot push the sentence off screen.
  it("caps a self-declared app name at 60 characters", async () => {
    respond([item({ client_name: "N".repeat(80) })]);
    renderWithProviders(<McpPendingApprovals />);

    expect(
      await screen.findByText(`${"N".repeat(60)} wants to publish a post to @janet · X now`)
    ).toBeInTheDocument();
  });

  it("counts down, and drops a row whose ten minutes are up", async () => {
    respond([
      item(),
      item({
        proposal_id: "expired",
        client_name: "ChatGPT",
        expires_at: new Date(Date.now() - 1_000).toISOString(),
      }),
    ]);
    renderWithProviders(<McpPendingApprovals />);

    await screen.findByTestId("mcp-pending-approvals");
    expect(screen.getAllByTestId("mcp-pending-approval")).toHaveLength(1);
    expect(screen.queryByText(/ChatGPT/)).toBeNull();
    expect(screen.getByTestId("mcp-pending-expires").textContent).toMatch(
      /^Expires in 10:0\d$/
    );
  });

  it("refetches when a decision fires the notifications event", async () => {
    respond([]);
    renderWithProviders(<McpPendingApprovals />);

    await waitFor(() => expect(mocked).toHaveBeenCalledTimes(1));
    act(() => {
      window.dispatchEvent(new CustomEvent(NOTIFICATIONS_CHANGED_EVENT));
    });
    await waitFor(() => expect(mocked).toHaveBeenCalledTimes(2));
  });

  it("polls every 30 s and leaves a hidden tab alone", async () => {
    vi.useFakeTimers();
    respond([]);
    renderWithProviders(<McpPendingApprovals />);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(mocked).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000);
    });
    expect(mocked).toHaveBeenCalledTimes(2);

    Object.defineProperty(document, "hidden", { configurable: true, get: () => true });
    try {
      await act(async () => {
        await vi.advanceTimersByTimeAsync(30_000);
      });
      expect(mocked).toHaveBeenCalledTimes(2);
    } finally {
      Object.defineProperty(document, "hidden", { configurable: true, get: () => false });
    }
  });
});
