/**
 * The Meta callback page spends the code once and then connects, opens the
 * picker, or names the refusal with a way on. The service is mocked: the
 * subject is what the page does with each answer.
 */
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mockRouter, setSearchParams } from "@/test/setup";
import { renderWithProviders } from "@/test/render";
import { ApiError, setAuthToken } from "@/services/api";
import { setOAuthConnectWay, setOAuthEntryPoint } from "@/services/connectors";

const svc = vi.hoisted(() => ({
  metaCallback: vi.fn(),
  metaSelect: vi.fn(),
  getInstagramAuthUrl: vi.fn(),
  getFacebookAuthUrl: vi.fn(),
}));
vi.mock("@/services/metaConnect", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/metaConnect")>()),
  ...svc,
}));

const ready = vi.hoisted(() => ({ capture: vi.fn() }));
vi.mock("@/lib/analyticsReady", async (orig) => ({ ...(await orig<typeof import("@/lib/analyticsReady")>()), captureWhenReady: ready.capture }));

import { MetaCallbackView } from "@/components/connectors/meta/MetaCallbackView";

beforeEach(() => {
  setAuthToken("token");
  setSearchParams({ code: "c0de", state: "st4te" });
});

describe("MetaCallbackView", () => {
  it("connected at once: the code is spent once and Channels opens with the new row", async () => {
    svc.metaCallback.mockResolvedValue({ status: "connected", connections: [{ id: "c1" }] });
    setOAuthEntryPoint("accounts_page", "/settings/channels");
    renderWithProviders(<MetaCallbackView network="instagram" />);
    await waitFor(() => expect(mockRouter.replace).toHaveBeenCalledWith("/settings/channels"));
    expect(svc.metaCallback).toHaveBeenCalledTimes(1);
    expect(svc.metaCallback).toHaveBeenCalledWith("c0de", "st4te", "accounts_page");
  });

  it("several Pages: the picker, and the picked ones sent with the grant", async () => {
    svc.metaCallback.mockResolvedValue({
      status: "select",
      grant_id: "g1",
      network: "facebook",
      candidates: [
        { id: "p1", kind: "page", name: "Reverie", already_connected: false },
        { id: "p2", kind: "page", name: "Second", already_connected: true },
      ],
    });
    svc.metaSelect.mockResolvedValue({ connections: [{ id: "c1" }] });
    renderWithProviders(<MetaCallbackView network="facebook" />);
    await userEvent.click(await screen.findByRole("checkbox", { name: /Reverie/ }));
    await userEvent.click(screen.getByTestId("meta-picker-submit"));
    expect(svc.metaSelect).toHaveBeenCalledWith("g1", ["p1"]);
    await waitFor(() => expect(mockRouter.replace).toHaveBeenCalledWith("/settings/channels"));
  });

  it("cancelled on Meta's page: no request, a clear message, and Back to where it started", async () => {
    setSearchParams({ error: "access_denied", error_reason: "user_denied" });
    setOAuthEntryPoint("welcome");
    renderWithProviders(<MetaCallbackView network="facebook" />);
    expect(await screen.findByTestId("meta-callback-problem")).toHaveAttribute("data-problem", "cancelled");
    expect(screen.getByText("Connection cancelled")).toBeInTheDocument();
    expect(svc.metaCallback).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(mockRouter.replace).toHaveBeenCalledWith("/welcome");
  });

  it("no session: the code is not spent, the sign-in opens, and the failure is counted", async () => {
    localStorage.removeItem("auth_token");
    setOAuthEntryPoint("welcome");
    renderWithProviders(<MetaCallbackView network="instagram" />);
    await waitFor(() => expect(mockRouter.replace).toHaveBeenCalledWith("/login"));
    expect(svc.metaCallback).not.toHaveBeenCalled();
    expect(ready.capture).toHaveBeenCalledWith("oauth_connect_failed", expect.objectContaining({
      platform: "instagram", entry_point: "welcome", reason: "no_session",
    }));
  });

  it("declined permissions: which ones, and Try again restarts the same way in", async () => {
    svc.metaCallback.mockRejectedValue(
      new ApiError(400, "Permissions declined", {
        body: { detail: "Permissions declined", code: "meta_permissions_declined", missing: ["instagram_business_content_publish"] },
      }),
    );
    svc.getInstagramAuthUrl.mockReturnValue(new Promise(() => {}));
    setOAuthConnectWay("instagram_standalone");
    renderWithProviders(<MetaCallbackView network="instagram" />);
    expect(await screen.findByTestId("meta-missing-permissions")).toHaveTextContent(
      "Missing: instagram_business_content_publish",
    );
    await userEvent.click(screen.getByTestId("meta-callback-retry"));
    expect(svc.getInstagramAuthUrl).toHaveBeenCalledWith("instagram_login");
  });
});
