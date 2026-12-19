import { beforeEach, describe, expect, it, vi } from "vitest";
import { renderWithProviders, screen, userEvent, within } from "@/test/render";
import { setSearchParams } from "@/test/setup";
import type { McpApproval } from "@/services/mcpApproval";
import type { McpDeliveryPreview } from "./DeliveryPreview";
import { McpApprovalScreen } from "./McpApprovalScreen";

const mocks = vi.hoisted(() => ({ get: vi.fn(), decide: vi.fn() }));
const session = vi.hoisted(() => ({
  user: null as { id: string; email: string } | null,
  isLoading: false,
}));
vi.mock("@/services/mcpApproval", () => ({ getMcpApproval: mocks.get, decideMcpApproval: mocks.decide }));
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => session }));
vi.mock("@/services/api", async (original) => ({
  ...(await original<typeof import("@/services/api")>()),
  getAuthToken: () => "session-token",
}));

const guard = vi.hoisted(() => ({ mayClick: true }));
vi.mock("@/components/mcp/useAllowGuard", () => ({ useAllowGuard: () => () => guard.mayClick }));

import { ApiError } from "@/services/api";
import { NOTIFICATIONS_CHANGED_EVENT } from "@/types/notification";

const PROPOSAL = "p".repeat(43);

type Preview = NonNullable<McpApproval["preview"]>;

function delivery(handle: string, text: string, overrides: Partial<Preview["parts"][number]> = {}): Preview {
  return {
    account: { connection_id: `conn-${handle}`, handle },
    kind: "publish",
    post_id: `post-${handle}-${text}`,
    share_with_followers: true,
    parts: [{ n: 1, text, chars: text.length, media: 0, media_ids: [], attachments: [], ...overrides }],
  };
}

function pending(body: Partial<McpApproval>): McpApproval {
  return { state: "pending", expires_at: "2999-01-01T00:00:00Z", ...body };
}

beforeEach(() => {
  guard.mayClick = true;
  mocks.get.mockReset();
  mocks.decide.mockReset();
  session.user = null;
  setSearchParams({ proposal: PROPOSAL });
});

describe("McpApprovalScreen", () => {

  it("decides nothing on an Allow click its guard refuses; Deny stays live", async () => {
    mocks.get.mockResolvedValue(pending({ preview: delivery("first", "Morning post") }));
    mocks.decide.mockResolvedValue({ state: "denied" });
    guard.mayClick = false;
    renderWithProviders(<McpApprovalScreen />);

    await userEvent.click(await screen.findByRole("button", { name: /^Allow/ }));
    expect(mocks.decide).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Deny" }));
    expect(mocks.decide).toHaveBeenCalledWith(PROPOSAL, false);
  });

  it("keeps Allow off when any delivery in the batch has media it cannot show", async () => {
    mocks.get.mockResolvedValue(pending({
      items: [delivery("first", "Fine"), delivery("second", "Missing image", { media: 1, media_ids: ["m1"] })],
      cost: { credits_total: 2, credits_available: null },
    }));

    renderWithProviders(<McpApprovalScreen />);

    expect(await screen.findByRole("button", { name: "Allow all 2 deliveries" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Deny" })).toBeEnabled();
  });

  it("still shows a single delivery without batch labels", async () => {
    mocks.get.mockResolvedValue(pending({
      preview: delivery("solo", "Just one"),
      cost: { credits_per_delivery: 1, credits_available: 5 },
    }));

    renderWithProviders(<McpApprovalScreen />);

    expect(await screen.findByText("Just one")).toBeInTheDocument();
    expect(screen.getByText("As soon as your AI app continues")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Allow this delivery" })).toBeEnabled();
    expect(screen.queryByText(/Delivery 1 of/)).not.toBeInTheDocument();
  });

  it("a free delivery names no price", async () => {
    mocks.get.mockResolvedValue(pending({
      preview: delivery("solo", "Just one"),
      cost: { credits_per_delivery: 0, credits_available: 5 },
    }));

    renderWithProviders(<McpApprovalScreen />);

    expect(await screen.findByText("Just one")).toBeInTheDocument();
    expect(screen.queryByText(/credit/)).not.toBeInTheDocument();
  });

  /**
   * An AI app can propose a delivery that is a REPLY to a reply the user got on
   * X. Approving one without being told whom it answers is approving blind —
   * "Thanks! The scheduler does the heavy lifting" reads as a stand-alone post.
   */
  it("says whom a reply delivery answers, above the copy", async () => {
    const withReply: McpDeliveryPreview = {
      ...delivery("solo", "Thanks! The scheduler does the heavy lifting"),
      reply_to: {
        id: "1949000000000000001",
        url: "https://x.com/someone/status/1949000000000000001",
        author: "someone",
        text: "How are you getting that much reach without ads?",
      },
    };
    mocks.get.mockResolvedValue(pending({ preview: withReply, cost: { credits_per_delivery: 1, credits_available: 5 } }));

    renderWithProviders(<McpApprovalScreen />);

    const line = await screen.findByTestId("reply-target-line");
    expect(line).toHaveTextContent("Replying to @someone");
    expect(screen.getByText("Next available reply slot")).toBeInTheDocument();
    expect(line).toHaveTextContent("How are you getting that much reach without ads?");
    expect(screen.getByRole("link", { name: "View on X" })).toHaveAttribute(
      "href",
      "https://x.com/someone/status/1949000000000000001",
    );
  });

  it("shows no reply line for an ordinary delivery", async () => {
    mocks.get.mockResolvedValue(pending({ preview: delivery("solo", "Just one") }));

    renderWithProviders(<McpApprovalScreen />);

    expect(await screen.findByText("Just one")).toBeInTheDocument();
    expect(screen.getByText("As soon as your AI app continues")).toBeInTheDocument();
    expect(screen.queryByTestId("reply-target-line")).not.toBeInTheDocument();
  });
});

/**
 * Wave 3: the screen used to leave three states without a
 * way forward — a self-declared app that was never named, a denial that told the
 * user nothing to do next, a 404 that offered Retry forever, and a mangled link
 * dressed up as an expiry.
 */
describe("McpApprovalScreen — who is asking, and the dead ends", () => {
  it("names the asking app as plain text, capped at 60 characters", async () => {
    mocks.get.mockResolvedValue(pending({ preview: delivery("solo", "Hi"), client_name: "Claude" }));
    const { unmount } = renderWithProviders(<McpApprovalScreen />);
    expect(await screen.findByTestId("approve-requested-by")).toHaveTextContent("Requested by Claude");
    unmount();

    // No "unknown app" filler when the connector declared no name.
    mocks.get.mockResolvedValue(pending({ preview: delivery("solo", "Hi"), client_name: null }));
    const anonymous = renderWithProviders(<McpApprovalScreen />);
    await screen.findByText("Hi");
    expect(screen.queryByTestId("approve-requested-by")).toBeNull();
    anonymous.unmount();

    mocks.get.mockResolvedValue(pending({ preview: delivery("solo", "Hi"), client_name: "A".repeat(70) }));
    renderWithProviders(<McpApprovalScreen />);
    expect(await screen.findByTestId("approve-requested-by")).toHaveTextContent(
      `Requested by ${"A".repeat(59)}…`
    );
  });

  it("names a key as one, from its kind and bare label", async () => {
    mocks.get.mockResolvedValue(pending({
      preview: delivery("solo", "Hi"), client_name: "API key · n8n", client_kind: "api_key", client_label: "n8n",
    }));
    const { unmount } = renderWithProviders(<McpApprovalScreen />);
    expect(await screen.findByTestId("approve-requested-by")).toHaveTextContent("Requested by API key · n8n");
    unmount();

    mocks.get.mockResolvedValue(pending({
      preview: delivery("solo", "Hi"), client_name: "API key", client_kind: "api_key", client_label: null,
    }));
    renderWithProviders(<McpApprovalScreen />);
    expect(await screen.findByTestId("approve-requested-by")).toHaveTextContent(/^Requested by API key$/);
  });

  it("words a key's request as the key's, never an AI app's, down to the access link", async () => {
    mocks.get.mockResolvedValue(pending({
      preview: delivery("solo", "Hi"), client_name: "API key · n8n", client_kind: "api_key", client_label: "n8n",
    }));
    const { container, unmount } = renderWithProviders(<McpApprovalScreen />);
    expect(await screen.findByText("Review this API key delivery")).toBeInTheDocument();
    expect(screen.getByText(/The tool using your API key can continue after you approve/)).toBeInTheDocument();
    expect(screen.getByText("As soon as the tool using your API key continues")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Manage API keys" })).toHaveAttribute("href", "/settings/api-keys");
    expect(container).not.toHaveTextContent(/AI app/);
    unmount();

    mocks.get.mockResolvedValue({ state: "revoked", client_kind: "api_key", client_label: "laptop" } as McpApproval);
    const revoked = renderWithProviders(<McpApprovalScreen />);
    expect(await screen.findByText("This API key can no longer publish, or API access is paused.")).toBeInTheDocument();
    expect(revoked.container).not.toHaveTextContent(/AI app/);
  });

  it("keeps an AI app's wording and its own name", async () => {
    mocks.get.mockResolvedValue({ state: "revoked", client_name: "Claude", client_kind: "ai_app" } as McpApproval);
    renderWithProviders(<McpApprovalScreen />);
    expect(await screen.findByText("This AI app can no longer publish, or AI access is paused.")).toBeInTheDocument();
    expect(screen.getByTestId("approve-requested-by")).toHaveTextContent("Requested by Claude");
    expect(screen.getByRole("link", { name: "Manage AI app access" })).toHaveAttribute("href", "/settings/ai-apps");
  });

  it("tells a denying user what to do next, and pokes the bell", async () => {
    mocks.get.mockResolvedValue(pending({ preview: delivery("solo", "Just one"), cost: { credits_per_delivery: 1, credits_available: 5 } }));
    mocks.decide.mockResolvedValue({ state: "denied" });
    const changed = vi.fn();
    window.addEventListener(NOTIFICATIONS_CHANGED_EVENT, changed);

    renderWithProviders(<McpApprovalScreen />);
    await userEvent.click(await screen.findByRole("button", { name: "Deny" }));

    expect(
      await screen.findByText(
        "Denied. Nothing will be published. Tell your AI app you denied it — or ask it for a new preview if you want changes."
      )
    ).toBeInTheDocument();
    // The pending-approval notification is settled either way, so the bell is
    // told without a reload (`useNotifications` listens on window).
    expect(changed).toHaveBeenCalledTimes(1);
    window.removeEventListener(NOTIFICATIONS_CHANGED_EVENT, changed);
  });

  it("sends a 404 to switch account instead of retrying forever", async () => {
    session.user = { id: "u1", email: "other@example.com" };
    mocks.get.mockRejectedValue(new ApiError(404, "Not found"));

    renderWithProviders(<McpApprovalScreen />);

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "This approval belongs to a different Postory account — you’re signed in as other@example.com. Switch account to review it."
    );
    expect(screen.getByRole("button", { name: "Switch account" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  });

  it("omits the email clause when no signed-in user is available", async () => {
    mocks.get.mockRejectedValue(new ApiError(404, "Not found"));
    renderWithProviders(<McpApprovalScreen />);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "This approval belongs to a different Postory account. Switch account to review it."
    );
  });

  it("never shows one proposal's preview beside another's Allow after a client navigation", async () => {
    const OTHER = "q".repeat(43);
    let resolveOther: (value: McpApproval) => void = () => {};
    mocks.get.mockImplementation((id: string) => id === PROPOSAL
      ? Promise.resolve(pending({ preview: delivery("first", "Seen post"), cost: { credits_per_delivery: 1 } }))
      : new Promise<McpApproval>((resolve) => { resolveOther = resolve; }));
    mocks.decide.mockResolvedValue({ state: "approved" });

    const view = renderWithProviders(<McpApprovalScreen />);
    expect(await screen.findByText("Seen post")).toBeInTheDocument();

    setSearchParams({ proposal: OTHER });
    view.rerender(<McpApprovalScreen />);

    expect(screen.queryByText("Seen post")).toBeNull();
    expect(screen.queryByRole("button", { name: "Allow this delivery" })).toBeNull();

    resolveOther(pending({ preview: delivery("second", "Unseen post"), cost: { credits_per_delivery: 1 } }));
    expect(await screen.findByText("Unseen post")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Allow this delivery" }));
    expect(mocks.decide).toHaveBeenCalledWith(OTHER, true);
  });

  it("calls a mangled link incomplete rather than expired", async () => {
    setSearchParams({ proposal: "not-a-proposal" });
    renderWithProviders(<McpApprovalScreen />);

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "This approval link is incomplete or invalid. Open the link from your AI app again, or ask it for a new preview."
    );
    expect(screen.queryByText(/has expired/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(mocks.get).not.toHaveBeenCalled();
  });
});
