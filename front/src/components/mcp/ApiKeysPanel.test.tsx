/**
 * AI apps → API keys: a created key is shown once (and only until "I've copied
 * it"), the list never carries the secret, rotate shows the new one with the
 * 24-hour note, and revoke asks first.
 */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { toast } from "sonner";
import { describe, expect, it, vi, beforeEach } from "vitest";

import en from "@/locales/en.json";
import { ApiError } from "@/services/api";
import { renderWithProviders } from "@/test/render";
import {
  createApiKey,
  listApiKeys,
  revokeApiKey,
  rotateApiKey,
  type ApiKey,
  type ApiKeysResponse,
} from "@/services/apiKeys";

import { ApiKeysPanel } from "./ApiKeysPanel";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());
vi.mock("@/services/apiKeys", () => ({
  listApiKeys: vi.fn(),
  createApiKey: vi.fn(),
  rotateApiKey: vi.fn(),
  revokeApiKey: vi.fn(),
}));

const SECRET = "pst_abcdefghijkl_s3cretS3cretS3cretS3cretS3cretS3cretAB12";

function key(overrides: Partial<ApiKey> = {}): ApiKey {
  return {
    id: "k1",
    grant_id: "g1",
    name: "n8n",
    kind: "api_key",
    display: "pst_abcdefghijkl_…AB12",
    scopes: ["postory:read", "postory:drafts", "postory:data"],
    status: "active",
    paused_at: null,
    created_at: new Date(Date.now() - 60_000).toISOString(),
    rotated_at: null,
    previous_valid_until: null,
    last_used_at: null,
    last_used_tool: null,
    cancelled_schedules: 0,
    ...overrides,
  };
}

function page(keys: ApiKey[]): ApiKeysResponse {
  return {
    keys,
    available_scopes: ["postory:read", "postory:drafts", "postory:publish", "postory:data", "postory:import"],
    server_url: "https://postory.io/mcp",
    copies_offered: false, max_keys: 10,
  };
}

const scrollIntoView = vi.fn();

beforeEach(() => {
  scrollIntoView.mockReset();
  Element.prototype.scrollIntoView = scrollIntoView;
  vi.mocked(listApiKeys).mockReset();
  vi.mocked(createApiKey).mockReset();
  vi.mocked(rotateApiKey).mockReset();
  vi.mocked(revokeApiKey).mockReset();
});

describe("ApiKeysPanel", () => {
  it("creates a key with the ticked permissions and shows it once", async () => {
    vi.mocked(listApiKeys).mockResolvedValue(page([]));
    vi.mocked(createApiKey).mockResolvedValue({ key: key(), secret: SECRET });
    const user = userEvent.setup();
    renderWithProviders(<ApiKeysPanel />);

    expect(await screen.findByTestId("api-keys-empty")).toBeInTheDocument();
    await user.type(screen.getByTestId("api-key-name"), "n8n");
    await user.click(screen.getByTestId("api-key-scope-postory:data"));
    await user.click(screen.getByTestId("api-key-create-submit"));

    expect(createApiKey).toHaveBeenCalledWith("n8n", ["postory:data"]);
    expect(await screen.findByTestId("api-key-secret-value")).toHaveTextContent(SECRET);
    // Replay and autocapture never see it; the rest of the card stays recorded.
    expect(screen.getByTestId("api-key-secret-value")).toHaveClass("ph-no-capture");
    expect(screen.getByTestId("api-key-secret")).not.toHaveClass("ph-no-capture");
    // Beside the key it shows once: how to call with it, in a new tab.
    const howTo = within(screen.getByTestId("api-key-secret-docs")).getByRole("link", { name: "Quickstart" });
    expect(howTo).toHaveAttribute("href", "/docs/api/quickstart");
    expect(howTo).toHaveAttribute("target", "_blank");
    // The list shows only the tail, never the secret.
    const card = screen.getByTestId("api-key-card");
    expect(within(card).getByTestId("api-key-display")).toHaveTextContent("pst_abcdefghijkl_…AB12");
    expect(card.textContent).not.toContain(SECRET);

    await user.click(screen.getByTestId("api-key-secret-done"));
    expect(screen.queryByTestId("api-key-secret")).toBeNull();
    expect(document.body.textContent).not.toContain(SECRET);
  });

  it("imports cannot be ticked without account data", async () => {
    vi.mocked(listApiKeys).mockResolvedValue(page([]));
    renderWithProviders(<ApiKeysPanel />);

    expect(await screen.findByTestId("api-key-scope-postory:import")).toBeDisabled();
    expect(screen.getByTestId("api-key-scope-postory:drafts")).toBeDisabled();
  });

  it("rotates after a confirm and says the old key works 24 hours", async () => {
    vi.mocked(listApiKeys).mockResolvedValue(page([key()]));
    vi.mocked(rotateApiKey).mockResolvedValue({
      key: key({ previous_valid_until: new Date(Date.now() + 86_400_000).toISOString() }),
      secret: SECRET,
    });
    const user = userEvent.setup();
    renderWithProviders(<ApiKeysPanel />);

    await user.click(await screen.findByTestId("api-key-rotate"));
    await user.click(screen.getByTestId("api-key-confirm"));

    expect(rotateApiKey).toHaveBeenCalledWith("k1");
    const secret = await screen.findByTestId("api-key-secret-value");
    expect(secret).toHaveTextContent(SECRET);
    // The card renders at the panel top, far above the rotated key: it is
    // scrolled to and its key focused, so it cannot pass unseen.
    expect(scrollIntoView).toHaveBeenCalled();
    expect(secret).toHaveFocus();
    expect(screen.getByText(/The old key keeps working for 24 hours\./)).toBeInTheDocument();
    expect(screen.getByTestId("api-key-overlap")).toBeInTheDocument();
  });

  it("revokes only after the confirm and drops the key from the list", async () => {
    vi.mocked(listApiKeys).mockResolvedValue(page([key()]));
    vi.mocked(revokeApiKey).mockResolvedValue(key({ status: "revoked", cancelled_schedules: 2 }));
    const user = userEvent.setup();
    renderWithProviders(<ApiKeysPanel />);

    await user.click(await screen.findByTestId("api-key-revoke"));
    expect(revokeApiKey).not.toHaveBeenCalled();
    await user.click(screen.getByTestId("api-key-confirm"));

    await waitFor(() => expect(revokeApiKey).toHaveBeenCalledWith("k1"));
    await waitFor(() => expect(screen.queryByTestId("api-key-card")).toBeNull());
  });

  it("says a refusal by its code", async () => {
    vi.mocked(toast.error).mockClear();
    vi.mocked(listApiKeys).mockResolvedValue(page([key()]));
    vi.mocked(createApiKey).mockRejectedValue(
      new ApiError(409, "You already have 10 API keys. Revoke one to create another.", {
        body: { detail: "You already have 10 API keys. Revoke one to create another.", code: "api_key_limit", limit: 10 },
      }),
    );
    vi.mocked(rotateApiKey).mockRejectedValue(new ApiError(404, "API key not found"));
    const user = userEvent.setup();
    renderWithProviders(<ApiKeysPanel />);

    await user.type(await screen.findByTestId("api-key-name"), "Script");
    await user.click(screen.getByTestId("api-key-create-submit"));
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith("You already have 10 API keys. Revoke one to create another."),
    );

    await user.click(screen.getByTestId("api-key-rotate"));
    await user.click(screen.getByTestId("api-key-confirm"));
    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(2));
    const [title, options] = vi.mocked(toast.error).mock.calls[1];
    expect(title).toBe(en["mcp.keys.rotate_error"]);
    expect(options).toEqual({ description: expect.any(String) });
  });

  it("says when the key cap is reached", async () => {
    vi.mocked(listApiKeys).mockResolvedValue({ ...page([key()]), max_keys: 1 });
    renderWithProviders(<ApiKeysPanel />);

    expect(await screen.findByTestId("api-key-cap")).toBeInTheDocument();
    expect(screen.getByTestId("api-key-create-submit")).toBeDisabled();
  });

  it("a key a sign-out everywhere stopped takes no slot", async () => {
    vi.mocked(listApiKeys).mockResolvedValue({ ...page([key({ status: "revoked" })]), max_keys: 1 });
    renderWithProviders(<ApiKeysPanel />);

    expect(await screen.findByTestId("api-key-card")).toBeInTheDocument();
    expect(screen.queryByTestId("api-key-cap")).toBeNull();
  });

  it("a stopped key offers Revoke, never a Rotate that could not work", async () => {
    vi.mocked(listApiKeys).mockResolvedValue(page([key({ status: "revoked" })]));
    vi.mocked(revokeApiKey).mockResolvedValue(key({ status: "revoked" }));
    const user = userEvent.setup();
    renderWithProviders(<ApiKeysPanel />);

    const card = await screen.findByTestId("api-key-card");
    expect(card).toHaveTextContent("This key stopped working");
    expect(within(card).queryByTestId("api-key-rotate")).toBeNull();
    await user.click(within(card).getByTestId("api-key-revoke"));
    await user.click(screen.getByTestId("api-key-confirm"));
    await waitFor(() => expect(revokeApiKey).toHaveBeenCalledWith("k1"));
    await waitFor(() => expect(screen.queryByTestId("api-key-card")).toBeNull());
  });

  it("a stale page's rotate of a stopped key says so from the catalogue and drops Rotate", async () => {
    vi.mocked(toast.error).mockClear();
    vi.mocked(listApiKeys).mockResolvedValue(page([key()]));
    const english = "This key stopped working when you signed out everywhere or changed your password. Create a new key.";
    vi.mocked(rotateApiKey).mockRejectedValue(
      new ApiError(409, english, { body: { detail: english, code: "api_key_stopped" } }),
    );
    const user = userEvent.setup();
    renderWithProviders(<ApiKeysPanel />);

    await user.click(await screen.findByTestId("api-key-rotate"));
    await user.click(screen.getByTestId("api-key-confirm"));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(en["mcp.keys.stopped"]));
    expect(JSON.stringify(vi.mocked(toast.error).mock.calls)).not.toContain(english);
    await waitFor(() => expect(screen.queryByTestId("api-key-rotate")).toBeNull());
    expect(screen.getByTestId("api-key-card")).toHaveTextContent(en["mcp.keys.stopped"]);
    expect(screen.queryByTestId("api-key-secret")).toBeNull();
  });


  it("links the quickstart from the empty list and each permission's meaning from the form", async () => {
    vi.mocked(listApiKeys).mockResolvedValue(page([]));
    renderWithProviders(<ApiKeysPanel />);

    const empty = await screen.findByTestId("api-keys-empty");
    expect(within(empty).getByRole("link", { name: "Quickstart" })).toHaveAttribute("href", "/docs/api/quickstart");
    expect(within(screen.getByTestId("api-key-scopes-docs")).getByRole("link", { name: "Authentication" })).toHaveAttribute(
      "href",
      "/docs/api/authentication#scopes"
    );
  });
});
