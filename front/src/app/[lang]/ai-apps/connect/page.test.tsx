/**
 * The MCP consent page's permission rows.
 *
 * Pinned: the four rows and their order, "Postory drafts" ticked and locked,
 * every optional row ticked by default, a row the client never asked for not
 * rendered, a row whose prerequisite was unticked going off with it, and the
 * body the Allow button sends — the backend grants the drafts row whatever
 * arrives, so only the optional scopes travel.
 *
 * The API module is mocked: the subject is what the page offers and sends, not
 * the HTTP call. `safeMcpCallback` answers null so Allow ends in the error
 * phase instead of a jsdom navigation.
 */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithProviders } from "@/test/render";
import { mockRouter, setSearchParams } from "@/test/setup";

const api = vi.hoisted(() => ({
  apiRequest: vi.fn(),
  getAuthToken: vi.fn(() => "token"),
  markFullPageNavigation: vi.fn(),
}));
const session = vi.hoisted(() => ({ user: { id: "u1", email: "owner@example.com" }, isLoading: false }));
const signInForMcp = vi.hoisted(() => vi.fn());
const channels = vi.hoisted(() => ({ listConnectors: vi.fn(async () => ({ connectors: [{ platform: "youtube" }] })) }));
vi.mock("@/services/connectors", () => channels);
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => session }));
vi.mock("@/lib/mcpLogin", () => ({ signInForMcp }));
vi.mock("@/services/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/api")>()),
  ...api,
}));
vi.mock("@/lib/mcpCallback", () => ({ safeMcpCallback: () => null }));
const guard = vi.hoisted(() => ({ mayClick: true }));
vi.mock("@/components/mcp/useAllowGuard", () => ({ useAllowGuard: () => () => guard.mayClick }));

import McpConnectPage from "./page";
import { consumePendingAuthNext } from "@/lib/pendingAuthNext";
import { ApiError } from "@/services/api";

const ALL = [
  "postory:read",
  "postory:drafts",
  "postory:publish",
  "postory:data",
  "postory:import",
];

function answerTxn(scopes: string[], x_handles: string[] = []) {
  api.apiRequest.mockImplementation((url: string) =>
    url.startsWith("/api/mcp/oauth/txn/")
      ? Promise.resolve({ client_name: "Claude", scopes, x_handles, user_id: "u1", email: "owner@example.com", is_reconnect: false, queued_deliveries: 0 })
      : Promise.resolve({ redirect_url: "http://localhost:1/cb?code=x" })
  );
}

const box = (scope: string) => screen.getByTestId(`consent-scope-${scope}`);

describe("MCP consent page permissions", () => {
  beforeEach(() => {
    api.apiRequest.mockReset();
    api.getAuthToken.mockReturnValue("token");
    session.isLoading = false;
    guard.mayClick = true;
    signInForMcp.mockReset();
    setSearchParams({ txn: "t1" });
  });

  it("shows drafts locked on and both optional rows ticked, in order, under the MCP tile", async () => {
    answerTxn(ALL);
    renderWithProviders(<McpConnectPage />);

    await screen.findByText("Postory drafts");
    const labels = screen
      .getAllByRole("checkbox")
      .map((node) => node.getAttribute("aria-label"));
    expect(labels).toEqual([
      "Postory drafts",
      "Publish & schedule posts to your connected channels",
      "Read your channel data",
      "Refresh channel data",
    ]);
    expect(box("postory:drafts")).toBeDisabled();
    expect(box("postory:drafts")).toHaveAttribute("data-state", "checked");
    expect(box("postory:publish")).toHaveAttribute("data-state", "checked");
    expect(box("postory:data")).toHaveAttribute("data-state", "checked");
    expect(box("postory:import")).toHaveAttribute("data-state", "checked");
    expect(screen.getByText(/first saves the post as a Postory draft/)).toBeInTheDocument();
    expect(screen.getByText(/Your posts on X, Threads, Bluesky, Instagram, Facebook, TikTok and Pinterest/)).toBeInTheDocument();
    expect(
      // Generic MCP tile even for "Claude": a self-declared name does not get
      // a vendor logo on the consent screen.
      within(screen.getByText("Connect to Postory")).getByTestId("mcp-logo-tile")
    ).toBeInTheDocument();
    expect(screen.queryByTestId("ai-client-logo")).not.toBeInTheDocument();
  });

  it("approves nothing on an Allow click its guard refuses; Deny stays live", async () => {
    answerTxn(ALL);
    guard.mayClick = false;
    renderWithProviders(<McpConnectPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Allow" }));
    expect(api.apiRequest).toHaveBeenCalledTimes(1);
    await userEvent.click(screen.getByRole("button", { name: "Deny" }));
    expect(api.apiRequest).toHaveBeenLastCalledWith(
      "/api/mcp/oauth/consent",
      expect.objectContaining({ body: expect.objectContaining({ approve: false }) })
    );
  });

  it("sends only the optional scopes still ticked", async () => {
    answerTxn(ALL);
    const user = userEvent.setup();
    renderWithProviders(<McpConnectPage />);

    await user.click(await screen.findByTestId("consent-scope-postory:data"));
    await user.click(screen.getByRole("button", { name: "Allow" }));

    await waitFor(() =>
      expect(api.apiRequest).toHaveBeenCalledWith("/api/mcp/oauth/consent", {
        method: "POST",
        body: { txn_id: "t1", approve: true, approved_scopes: ["postory:publish"], expected_user_id: "u1" },
      })
    );
  });

  it("unticking account data unticks and disables getting account data", async () => {
    answerTxn(ALL);
    const user = userEvent.setup();
    renderWithProviders(<McpConnectPage />);

    await user.click(await screen.findByTestId("consent-scope-postory:data"));

    // The backend drops `postory:import` without `postory:data`
    // (`scopes.drop_unmet`), so a box left ticked here would grant nothing.
    expect(box("postory:import")).toHaveAttribute("data-state", "unchecked");
    expect(box("postory:import")).toBeDisabled();
    // The consent-screen note, not the Settings one: the fix here is the box
    // above, not reconnecting the app that is being connected right now.
    expect(
      screen.getByText("Tick Read your channel data to use this.")
    ).toBeInTheDocument();
    expect(screen.queryByText(/remove Postory in your AI app/)).toBeNull();
    // Ticking account data again leaves import off — the user turns it back on.
    await user.click(box("postory:data"));
    expect(box("postory:import")).toBeEnabled();
    expect(box("postory:import")).toHaveAttribute("data-state", "unchecked");
    expect(
      screen.queryByText("Tick Read your channel data to use this.")
    ).toBeNull();

    await user.click(screen.getByRole("button", { name: "Allow" }));
    await waitFor(() =>
      expect(api.apiRequest).toHaveBeenCalledWith("/api/mcp/oauth/consent", {
        method: "POST",
        body: {
          txn_id: "t1",
          approve: true,
          approved_scopes: ["postory:publish", "postory:data"],
          expected_user_id: "u1",
        },
      })
    );
  });

  it("names every channel the app will reach, a Discord server by its name, and none when there are none", async () => {
    answerTxn(ALL, ["@alpha · X", "Tea Club · Discord"]);
    const { unmount } = renderWithProviders(<McpConnectPage />);
    expect(await screen.findByTestId("consent-reach")).toHaveTextContent(
      "This app can reach @alpha · X, Tea Club · Discord, and any channel you connect later. Drafts and publishing work on all of them; reading your posts and answering the replies people leave you work on X, Threads, Bluesky, Instagram and Facebook."
    );
    unmount();

    answerTxn(ALL, ["@alpha · X"]);
    const single = renderWithProviders(<McpConnectPage />);
    expect(await screen.findByTestId("consent-reach")).toHaveTextContent(
      "This app can reach @alpha · X and any channel you connect later. Drafts and publishing work on all of them; reading your posts and answering the replies people leave you work on X, Threads, Bluesky, Instagram and Facebook."
    );
    single.unmount();

    answerTxn(ALL);
    renderWithProviders(<McpConnectPage />);
    await screen.findByText("Postory drafts");
    expect(screen.queryByTestId("consent-reach")).toBeNull();
  });

  it("says what to ask first, fitted to the connected channel; nothing with none connected", async () => {
    answerTxn(ALL, ["mychannel"]);
    const { unmount } = renderWithProviders(<McpConnectPage />);
    expect(await screen.findByTestId("consent-first-ask")).toHaveTextContent(
      "After you allow, ask your AI app: “Schedule my video to YouTube for tomorrow at 6 PM.”"
    );
    unmount();

    answerTxn(ALL);
    renderWithProviders(<McpConnectPage />);
    await screen.findByText("Postory drafts");
    expect(screen.queryByTestId("consent-first-ask")).toBeNull();
  });

  it("shows a directory connection nothing paid and no refresh row, and never sends that scope", async () => {
    api.apiRequest.mockImplementation((url: string) =>
      url.startsWith("/api/mcp/oauth/txn/")
        ? Promise.resolve({ client_name: "Claude", scopes: ALL, x_handles: [], listing: true, user_id: "u1", email: "owner@example.com", is_reconnect: false, queued_deliveries: 0 })
        : Promise.resolve({ redirect_url: "http://localhost:1/cb?code=x" })
    );
    const user = userEvent.setup();
    renderWithProviders(<McpConnectPage />);

    await screen.findByText("Postory drafts");
    expect(screen.queryByTestId("consent-scope-postory:import")).toBeNull();
    expect(document.body.textContent).not.toMatch(/AI work uses|credits? a refresh|make images|Auto-plug|RSS/i);
    await user.click(screen.getByRole("button", { name: /allow/i }));
    expect(api.apiRequest).toHaveBeenLastCalledWith("/api/mcp/oauth/consent", {
      method: "POST",
      body: { txn_id: "t1", approve: true, approved_scopes: ["postory:publish", "postory:data"], expected_user_id: "u1" },
    });
  });

  it("offers no row for a permission the client did not ask for", async () => {
    answerTxn(["postory:read", "postory:drafts", "postory:data"]);
    renderWithProviders(<McpConnectPage />);

    await screen.findByText("Postory drafts");
    expect(screen.queryByTestId("consent-scope-postory:publish")).toBeNull();
    expect(box("postory:data")).toHaveAttribute("data-state", "checked");
  });

  it("waits for authentication and identifies the consenting Postory account", async () => {
    answerTxn(ALL);
    session.isLoading = true;
    const view = renderWithProviders(<McpConnectPage />);
    expect(api.apiRequest).not.toHaveBeenCalled();
    session.isLoading = false;
    view.rerender(<McpConnectPage />);
    expect(await screen.findByText("Signed in as owner@example.com")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Use another account" }));
    expect(signInForMcp).toHaveBeenCalledWith("t1");
  });

  it.each(["view", "submit"])("preserves the consent transaction when %s returns 401", async (stage) => {
    answerTxn(ALL);
    if (stage === "view") api.apiRequest.mockRejectedValue(new ApiError(401, "Expired"));
    renderWithProviders(<McpConnectPage />);
    if (stage === "submit") {
      await screen.findByText("Postory drafts");
      api.apiRequest.mockRejectedValue(new ApiError(401, "Expired"));
      await userEvent.click(screen.getByRole("button", { name: "Allow" }));
    }
    await waitFor(() => expect(signInForMcp).toHaveBeenCalledWith("t1"));
    expect(screen.queryByText("Connection request unavailable")).toBeNull();
  });

  it.each(["view", "submit"])("asks an unverified user to confirm their email when %s answers email_not_verified, never /login", async (stage) => {
    const unverified = new ApiError(401, { detail: "Email not verified", code: "email_not_verified" });
    answerTxn(ALL);
    if (stage === "view") api.apiRequest.mockRejectedValue(unverified);
    renderWithProviders(<McpConnectPage />);
    if (stage === "submit") {
      await screen.findByText("Postory drafts");
      api.apiRequest.mockRejectedValue(unverified);
      await userEvent.click(screen.getByRole("button", { name: "Allow" }));
    }
    expect(await screen.findByText("Confirm your email first")).toBeInTheDocument();
    expect(screen.getByText(/Open the link we sent to owner@example\.com/)).toBeInTheDocument();
    expect(signInForMcp).not.toHaveBeenCalled();
    api.apiRequest.mockResolvedValue({ message: "sent" });
    await userEvent.click(screen.getByRole("button", { name: "Send the link again" }));
    await waitFor(() =>
      expect(api.apiRequest).toHaveBeenCalledWith(
        "/api/auth/resend-verification",
        expect.objectContaining({ method: "POST", body: { email: "owner@example.com" } }),
      ),
    );
    expect(await screen.findByRole("button", { name: "Sent. Check your inbox." })).toBeDisabled();
    expect(consumePendingAuthNext()).toMatch(/^\/ai-apps\/connect\?txn=./);
  });

  it("warns before replacement that all queued deliveries will be cancelled", async () => {
    api.apiRequest.mockResolvedValue({ client_name: "Claude", scopes: ALL, user_id: "u1", email: "owner@example.com", is_reconnect: true, queued_deliveries: 3 });
    renderWithProviders(<McpConnectPage />);
    expect(await screen.findByTestId("consent-reconnect")).toHaveTextContent("3 are queued now");
  });

  it("warns when no X account is connected, without blocking the decision", async () => {
    answerTxn(ALL);
    renderWithProviders(<McpConnectPage />);

    const warning = await screen.findByTestId("consent-no-account");
    expect(warning).toHaveTextContent(
      "No channel is connected to Postory yet. You can allow this app now: it can check any public X account. Drafts and publishing work on any channel you connect; reading your posts and answering the replies people leave you work on X, Threads, Bluesky, Instagram and Facebook."
    );
    // A same-tab navigation abandons the parked OAuth transaction, so the way
    // out of the warning has to open somewhere else.
    const link = within(warning).getByRole("link", { name: "Connect a channel" });
    expect(link).toHaveAttribute("href", "/settings/channels");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", expect.stringContaining("noopener"));
    expect(screen.getByRole("button", { name: "Allow" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Deny" })).toBeEnabled();
  });

  it("says nothing about missing accounts once one is connected", async () => {
    answerTxn(ALL, ["@alpha · X"]);
    renderWithProviders(<McpConnectPage />);
    await screen.findByTestId("consent-reach");
    expect(screen.queryByTestId("consent-no-account")).toBeNull();
  });

  it("leaves a way back into the product from a failed request", async () => {
    api.apiRequest.mockRejectedValue(new ApiError(404, "Gone"));
    renderWithProviders(<McpConnectPage />);
    expect(await screen.findByText("Connection request unavailable")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to AI apps" })).toHaveAttribute("href", "/settings/ai-apps");
  });

  it("does not approve stale consent after the active token changes", async () => {
    answerTxn(ALL);
    renderWithProviders(<McpConnectPage />);
    await screen.findByText("Postory drafts");
    api.getAuthToken.mockReturnValue("different-user-token");
    await userEvent.click(screen.getByRole("button", { name: "Allow" }));
    expect(api.apiRequest).toHaveBeenCalledTimes(1);
  });


  it.each([
    [{ client_name: "Claude", redirect_host: "claude.ai", name_verified: true }, "You’ll return to claude.ai.", false],
    // A self-declared name the callback host does not back: the phishing case.
    [{ client_name: "Claude", redirect_host: "evil.example", name_verified: false }, "You’ll return to evil.example.", true],
    [{ client_name: "Claude Code", redirect_host: "localhost", redirect_local: true }, "You’ll return to an app on this computer.", false],
  ])("always says where Allow returns, and flags a name its host does not back (%o)", async (txn, line, flagged) => {
    api.apiRequest.mockResolvedValue({ scopes: ALL, user_id: "u1", email: "owner@example.com", is_reconnect: false, queued_deliveries: 0, ...txn });
    renderWithProviders(<McpConnectPage />);

    expect(await screen.findByTestId("consent-redirect")).toHaveTextContent(line);
    const unverified = screen.queryByTestId("consent-unverified");
    if (flagged) {
      expect(unverified).toHaveTextContent("Postory can’t verify this app’s name: allow only if you trust evil.example.");
    } else {
      expect(unverified).toBeNull();
    }
  });

  it("sends a link with no connection request on to the AI apps page", async () => {
    setSearchParams({});
    mockRouter.replace.mockClear();
    renderWithProviders(<McpConnectPage />);

    await waitFor(() => expect(mockRouter.replace).toHaveBeenCalledWith("/settings/ai-apps"));
    expect(screen.queryByText("Connection request unavailable")).toBeNull();
    expect(api.apiRequest).not.toHaveBeenCalled();
  });
});
