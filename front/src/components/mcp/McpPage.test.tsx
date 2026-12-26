/**
 * AI agents tabs (Webhooks): Your agents · Connect an agent ·
 * Activity, the URL's `tab` choosing one, and the header's "Connect an agent"
 * opening Connect (and gone there). The panels that fetch are stubbed; Connect renders.
 */
import { redirect } from "next/navigation";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { CHATGPT_DIRECTORY_URL, CLAUDE_DIRECTORY_URL } from "@/components/mcp/server";
import { stubClipboard } from "@/test/fakes/browser";
import { renderWithProviders } from "@/test/render";

import { McpPage } from "./McpPage";

let search = "";
vi.mock("next/navigation", async (importOriginal) => ({
  ...(await importOriginal<typeof import("next/navigation")>()),
  useSearchParams: () => new URLSearchParams(search),
  redirect: vi.fn(),
}));
vi.mock("./McpSettings", () => ({ McpSettings: () => <div data-testid="stub-apps" /> }));
vi.mock("./McpActivityPanel", () => ({ McpActivityPanel: () => <div data-testid="stub-activity" /> }));
vi.mock("./ApiKeysPanel", () => ({ ApiKeysPanel: () => <div data-testid="stub-keys" /> }));
vi.mock("./WebhooksPanel", () => ({ WebhooksPanel: () => <div data-testid="stub-webhooks" /> }));
vi.mock("./McpPendingApprovals", () => ({ McpPendingApprovals: () => null }));

/** The backend's server URL — here another origin than the build-time one, as on a worktree stack. */
const RUNTIME_URL = "http://localhost:5581/mcp";
const listGrants = vi.fn();
vi.mock("@/services/mcp", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/mcp")>()),
  listGrants: () => listGrants(),
}));

beforeEach(() => {
  search = "";
  listGrants.mockReset();
  listGrants.mockResolvedValue({ server_url: RUNTIME_URL });
});

describe("McpPage tabs", () => {
  it("lists the three tabs and opens Your agents by default", () => {
    renderWithProviders(<McpPage />);
    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual([
      "Your agents", "Connect an agent", "Activity",
    ]);
    expect(screen.getByTestId("stub-apps")).toBeInTheDocument();
  });

  it("opens the tab the URL names; an unknown one (the removed CLI tab too) lands on Your agents", () => {
    search = "tab=activity";
    const { unmount } = renderWithProviders(<McpPage />);
    expect(screen.getByTestId("stub-activity")).toBeInTheDocument();
    unmount();

    for (const gone of ["tab=nope", "tab=cli"]) {
      search = gone;
      const page = renderWithProviders(<McpPage />);
      expect(screen.getByTestId("stub-apps")).toBeInTheDocument();
      page.unmount();
    }
  });

  it.each([["keys", "api-keys"], ["webhooks", "webhooks"]])("redirects old %s bookmarks to Settings without mounting a second form", (tab, section) => {
    search = `tab=${tab}&from=bookmark`;
    renderWithProviders(<McpPage />);
    expect(redirect).toHaveBeenCalledWith(`/settings/${section}?${search}`);
    expect(screen.queryByRole("tab")).not.toBeInTheDocument();
  });

  it.each([["chatgpt-web", "chatgpt-web"], ["codex-cli", "codex-cli"], ["unknown", "claude-web"]])("opens the guide for %s with a safe fallback", async (client, expected) => {
    search = `tab=connect&client=${client}`;
    renderWithProviders(<McpPage />);
    expect(await screen.findByTestId(`mcp-connect-app-${expected}`)).toHaveAttribute("aria-checked", "true");
  });



  it("Connect's last card is for scripts with an API key", async () => {
    search = "tab=connect";
    renderWithProviders(<McpPage />);
    const card = await screen.findByTestId("mcp-connect-scripts");
    expect(card).toHaveTextContent("Scripts and API keys");
    expect(card).not.toHaveTextContent("n8n");
    expect(within(card).getByRole("link", { name: "API keys" })).toHaveAttribute("href", "/settings/api-keys");
  });


  it.each(["", "tab=activity"])("the header's Connect an agent opens the Connect tab (%j)", async (from) => {
    const user = userEvent.setup();
    search = from;
    renderWithProviders(<McpPage />);
    await user.click(screen.getByTestId("mcp-header-connect"));
    expect(window.location.search).toBe("?tab=connect");
  });

  it("hands its focus to the Connect tab as it leaves", async () => {
    const user = userEvent.setup();
    const { rerender } = renderWithProviders(<McpPage />);
    await user.click(screen.getByTestId("mcp-header-connect"));
    search = "tab=connect";
    rerender(<McpPage />);
    await screen.findByTestId("mcp-connect-panel");
    expect(screen.getByRole("tab", { name: "Connect an agent" })).toHaveFocus();
  });

  it("the header's Connect an agent is not shown on the Connect tab, where it would do nothing", async () => {
    search = "tab=connect";
    renderWithProviders(<McpPage />);
    await screen.findByTestId("mcp-connect-panel");
    expect(screen.queryByTestId("mcp-header-connect")).not.toBeInTheDocument();
  });
});
