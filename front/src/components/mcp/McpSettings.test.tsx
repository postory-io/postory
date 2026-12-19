/**
 * Connected apps: a failed request's toast says what failed, and the control
 * goes back to what the server still holds.
 */
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { IntlProvider } from "react-intl";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import enMessages from "@/locales/en.json";
import { ApiError } from "@/services/api";
import { listGrants, updateGrantScopes, type McpGrant, type McpGrantsResponse } from "@/services/mcp";

import { McpSettings } from "./McpSettings";

vi.mock("@/services/mcp", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/mcp")>()),
  listGrants: vi.fn(),
  updateGrantScopes: vi.fn(),
}));

const toastError = vi.fn();
vi.mock("sonner", () => ({
  toast: { error: (...args: unknown[]) => toastError(...args), success: vi.fn() },
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/settings/ai-apps",
  useSearchParams: () => new URLSearchParams(),
}));

const ALL = ["postory:read", "postory:drafts", "postory:publish", "postory:data", "postory:import"];

const grant: McpGrant = {
  id: "g1",
  client_id: "c1",
  client_name: "Claude",
  app_family: "claude",
  older: false,
  scopes: ALL,
  grantable_scopes: ALL,
  status: "active",
  credentials_status: "active",
  created_at: "2026-09-13T10:00:00Z",
  last_used_at: null,
  last_used_tool: null,
  cancelled_schedules: 0,
  queued_schedules: 0,
  x_handles: [],
};

const page = {
  grants: [grant],
  access_paused: false,
  require_browser_approval: false,
  server_url: "https://postory.io/mcp",
  available_scopes: ALL,
} as McpGrantsResponse;

function renderIn() {
  const wrapper = ({ children }: { children: ReactNode }) => (
    <IntlProvider locale="en" defaultLocale="en" messages={enMessages as Record<string, string>} onError={() => {}}>
      {children}
    </IntlProvider>
  );
  return render(<McpSettings />, { wrapper });
}

const box = () => screen.findByTestId("mcp-scope-postory:data");

beforeEach(() => {
  vi.mocked(listGrants).mockResolvedValue(page);
  vi.mocked(updateGrantScopes).mockReset();
  toastError.mockReset();
});

describe("McpSettings failure toasts", () => {
  it("titles a 500 with what failed and puts the box back", async () => {
    vi.mocked(updateGrantScopes).mockRejectedValue(
      new ApiError(500, "Internal Server Error", { endpoint: "/api/mcp/grants/g1", method: "PATCH" }),
    );
    renderIn();
    await userEvent.setup().click(await box());

    await waitFor(() => expect(toastError).toHaveBeenCalledTimes(1));
    expect(toastError.mock.calls[0][0]).toBe(enMessages["mcp.manage.scope_change_error"]);
    await waitFor(async () => expect(await box()).toHaveAttribute("data-state", "checked"));
  });

  it("titles a network failure with what failed", async () => {
    vi.mocked(updateGrantScopes).mockRejectedValue(new TypeError("Failed to fetch"));
    renderIn();
    await userEvent.setup().click(await box());

    await waitFor(() => expect(toastError).toHaveBeenCalledTimes(1));
    expect(toastError.mock.calls[0][0]).toBe("Could not change what this agent may do.");
  });

  it("titles a failed load with what failed", async () => {
    vi.mocked(listGrants).mockRejectedValue(new ApiError(500, "boom", { endpoint: "/api/mcp/grants", method: "GET" }));
    vi.spyOn(console, "error").mockImplementation(() => {});
    renderIn();

    await waitFor(() => expect(toastError).toHaveBeenCalled());
    expect(toastError.mock.calls[0][0]).toBe(enMessages["mcp.manage.apps_error"]);
  });
});
