/**
 * AI apps → Webhooks: a created webhook's secret is shown once (until "I've
 * copied it"), the event boxes send the server's names, a test send reloads
 * the open delivery log, a refusal is worded by its code, delete asks first,
 * and Edit changes URL, name and events in place, sending only what changed.
 */
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/services/api";
import {
  createWebhook,
  deleteWebhook,
  listWebhookDeliveries,
  listWebhooks,
  testWebhook,
  updateWebhook,
  type Webhook,
  type WebhookDelivery,
  type WebhooksResponse,
} from "@/services/webhooks";
import { renderWithProviders } from "@/test/render";

import { WebhooksPanel } from "./WebhooksPanel";

vi.mock("@/services/webhooks", () => ({
  listWebhooks: vi.fn(),
  createWebhook: vi.fn(),
  updateWebhook: vi.fn(),
  deleteWebhook: vi.fn(),
  rotateWebhookSecret: vi.fn(),
  testWebhook: vi.fn(),
  listWebhookDeliveries: vi.fn(),
}));

const toastError = vi.fn();
const toastSuccess = vi.fn();
vi.mock("sonner", () => ({ toast: { error: (m: string) => toastError(m), success: (m: string) => toastSuccess(m) } }));

const SECRET = "whsec_c2VjcmV0c2VjcmV0c2VjcmV0c2VjcmV0c2Vj";
const EVENTS = ["post.published", "post.failed", "post.scheduled", "reply.received", "import.completed"] as const;

function hook(overrides: Partial<Webhook> = {}): Webhook {
  return {
    id: "w1",
    name: "hooks.example.com",
    url: "https://hooks.example.com/in",
    events: ["post.published"],
    connection_ids: null,
    is_enabled: true,
    disabled_reason: null,
    created_via: "web",
    secret_hint: "whsec_…2VjX",
    consecutive_failures: 0,
    created_at: new Date().toISOString(),
    last_success_at: null,
    last_failure_at: null,
    ...overrides,
  };
}

const page = (webhooks: Webhook[]): WebhooksResponse => ({ webhooks, available_events: [...EVENTS], max_webhooks: 10 });

function delivery(overrides: Partial<WebhookDelivery> = {}): WebhookDelivery {
  return {
    id: "d1", event_id: "e1", event_type: "webhook.test", status: "succeeded", attempt: 1,
    last_status_code: 200, last_error: null, response_ms: 12, next_attempt_at: null,
    created_at: new Date().toISOString(), delivered_at: new Date().toISOString(), ...overrides,
  };
}

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn();
  for (const fn of [listWebhooks, createWebhook, updateWebhook, deleteWebhook, testWebhook, listWebhookDeliveries]) vi.mocked(fn).mockReset();
  toastError.mockReset();
  toastSuccess.mockReset();
});

describe("WebhooksPanel", () => {
  it("creates a webhook with the ticked events and shows its secret once", async () => {
    vi.mocked(listWebhooks).mockResolvedValue(page([]));
    vi.mocked(createWebhook).mockResolvedValue({ webhook: hook({ events: ["post.published", "post.failed", "reply.received"] }), secret: SECRET });
    const user = userEvent.setup();
    renderWithProviders(<WebhooksPanel />);

    expect(await screen.findByTestId("webhooks-empty")).toBeInTheDocument();
    await user.type(screen.getByTestId("webhook-url"), "https://hooks.example.com/in");
    await user.click(screen.getByTestId("webhook-event-reply.received"));
    await user.click(screen.getByTestId("webhook-create-submit"));

    expect(createWebhook).toHaveBeenCalledWith({
      url: "https://hooks.example.com/in", name: undefined, events: ["post.published", "post.failed", "reply.received"],
    });
    expect(screen.getByTestId("webhook-secret-value")).toHaveTextContent(SECRET);
    expect(screen.getByTestId("webhook-secret-value")).toHaveClass("ph-no-capture");
    expect(screen.getByTestId("webhook-url-display")).toHaveClass("ph-no-capture");
    expect(screen.getByTestId("webhook-card")).not.toHaveTextContent(SECRET);
    await user.click(screen.getByTestId("webhook-secret-done"));
    expect(screen.queryByTestId("webhook-secret")).not.toBeInTheDocument();
  });

  it("a test send reloads the open delivery log", async () => {
    vi.mocked(listWebhooks).mockResolvedValue(page([hook()]));
    vi.mocked(listWebhookDeliveries).mockResolvedValueOnce({ webhook_id: "w1", deliveries: [] });
    vi.mocked(listWebhookDeliveries).mockResolvedValue({
      webhook_id: "w1",
      deliveries: [delivery(), delivery({ id: "d2", event_type: "post.published", status: "pending", attempt: 2, last_status_code: 503, next_attempt_at: new Date().toISOString() })],
    });
    vi.mocked(testWebhook).mockResolvedValue(delivery());
    const user = userEvent.setup();
    renderWithProviders(<WebhooksPanel />);

    await user.click(await screen.findByTestId("webhook-log-toggle"));
    expect(await screen.findByTestId("webhook-deliveries-empty")).toBeInTheDocument();
    await user.click(screen.getByTestId("webhook-test"));

    await waitFor(() => expect(screen.getAllByTestId("webhook-delivery-row")).toHaveLength(2));
    expect(screen.getAllByTestId("webhook-delivery-answer").map((cell) => cell.textContent)).toEqual(["HTTP 200", "HTTP 503"]);
    expect(screen.getByTestId("webhook-delivery-retry")).toBeInTheDocument();
  });

  it("a test the endpoint refuses with 410 turns its card off and promises no retry", async () => {
    vi.mocked(listWebhooks).mockResolvedValueOnce(page([hook()]));
    vi.mocked(listWebhooks).mockResolvedValue(page([hook({ is_enabled: false, disabled_reason: "gone" })]));
    vi.mocked(testWebhook).mockResolvedValue(delivery({ status: "failed", last_status_code: 410, delivered_at: null }));
    const user = userEvent.setup();
    renderWithProviders(<WebhooksPanel />);

    await user.click(await screen.findByTestId("webhook-test"));

    await waitFor(() => expect(toastError).toHaveBeenCalledWith("Test not delivered (HTTP 410). The webhook was turned off."));
    expect(screen.getByTestId("webhook-test")).toBeDisabled();
    expect(screen.getByTestId("webhook-off-reason")).toBeInTheDocument();
  });

  it("a test that will be retried says so", async () => {
    vi.mocked(listWebhooks).mockResolvedValue(page([hook()]));
    vi.mocked(testWebhook).mockResolvedValue(delivery({ status: "pending", last_status_code: 503, delivered_at: null }));
    const user = userEvent.setup();
    renderWithProviders(<WebhooksPanel />);

    await user.click(await screen.findByTestId("webhook-test"));
    await waitFor(() => expect(toastError).toHaveBeenCalledWith("Test not delivered (HTTP 503). It is retried like any delivery."));
  });

  it("words a private address refusal by its code", async () => {
    vi.mocked(listWebhooks).mockResolvedValue(page([]));
    vi.mocked(createWebhook).mockRejectedValue(
      new ApiError(422, { code: "private_address", message: "server words" }, { endpoint: "/api/webhooks", method: "POST" }),
    );
    const user = userEvent.setup();
    renderWithProviders(<WebhooksPanel />);

    await user.type(await screen.findByTestId("webhook-url"), "https://10.0.0.1/in");
    await user.click(screen.getByTestId("webhook-create-submit"));
    await waitFor(() => expect(toastError).toHaveBeenCalledWith(expect.stringContaining("private or local address")));
  });

  it.each([
    ["host_unresolved", "We couldn’t find that address. Check the host name in the URL."],
    ["bad_url", "Use an https:// address with no user name or password."],
    [undefined, "Check the URL (https:// only) and choose at least one event."],
    ["something_new", "Check the URL (https:// only) and choose at least one event."],
  ])("words an invalid_argument refusal by its reason (%s)", async (reason, text) => {
    vi.mocked(listWebhooks).mockResolvedValue(page([]));
    vi.mocked(createWebhook).mockRejectedValue(
      new ApiError(422, { code: "invalid_argument", message: "server words", ...(reason ? { reason } : {}) }, { endpoint: "/api/webhooks", method: "POST" }),
    );
    const user = userEvent.setup();
    renderWithProviders(<WebhooksPanel />);

    await user.type(await screen.findByTestId("webhook-url"), "https://nowhere.invalid/in");
    await user.click(screen.getByTestId("webhook-create-submit"));
    await waitFor(() => expect(toastError).toHaveBeenCalledWith(text));
  });


  it("says why Postory turned a webhook off, and deletes only after the confirm", async () => {
    vi.mocked(listWebhooks).mockResolvedValue(page([hook({ is_enabled: false, disabled_reason: "revoked", created_via: "mcp" })]));
    vi.mocked(deleteWebhook).mockResolvedValue(undefined);
    const user = userEvent.setup();
    renderWithProviders(<WebhooksPanel />);

    expect(await screen.findByTestId("webhook-off-reason")).toHaveTextContent("Turned off when the AI agent or API key that set it up lost access.");
    expect(screen.getByTestId("webhook-via")).toHaveTextContent(/^AI agent$/);
    expect(screen.getByTestId("webhook-test")).toBeDisabled();
    await user.click(screen.getByTestId("webhook-delete"));
    expect(deleteWebhook).not.toHaveBeenCalled();
    await user.click(screen.getByTestId("webhook-confirm"));
    await waitFor(() => expect(screen.getByTestId("webhooks-empty")).toBeInTheDocument());
    expect(deleteWebhook).toHaveBeenCalledWith("w1");
  });

  describe("edit", () => {
    const saved = () => hook({ name: "Zapier A", events: ["post.published", "post.failed"] });

    it("opens prefilled, keeps Save off until something changed, and sends only what changed", async () => {
      vi.mocked(listWebhooks).mockResolvedValue(page([saved()]));
      vi.mocked(updateWebhook).mockResolvedValue(hook({ url: "https://new.example.com/in", events: ["post.published"] }));
      const user = userEvent.setup();
      renderWithProviders(<WebhooksPanel />);

      await user.click(await screen.findByTestId("webhook-edit"));
      expect(screen.getByTestId("webhook-edit-url")).toHaveValue("https://hooks.example.com/in");
      expect(screen.getByTestId("webhook-edit-name")).toHaveValue("Zapier A");
      expect(screen.getByTestId("webhook-edit-event-post.published")).toHaveAttribute("data-state", "checked");
      expect(screen.getByTestId("webhook-edit-event-post.failed")).toHaveAttribute("data-state", "checked");
      expect(screen.getByTestId("webhook-edit-event-reply.received")).toHaveAttribute("data-state", "unchecked");
      expect(screen.getByTestId("webhook-edit-form")).toHaveTextContent("The secret stays the same.");
      const save = screen.getByTestId("webhook-edit-save");
      expect(save).toBeDisabled();

      // A box ticked off and on again is no change; an emptied URL or no event cannot be saved.
      await user.click(screen.getByTestId("webhook-edit-event-post.failed"));
      expect(save).toBeEnabled();
      await user.click(screen.getByTestId("webhook-edit-event-post.failed"));
      expect(save).toBeDisabled();
      await user.clear(screen.getByTestId("webhook-edit-url"));
      expect(save).toBeDisabled();

      await user.type(screen.getByTestId("webhook-edit-url"), "https://new.example.com/in");
      await user.click(screen.getByTestId("webhook-edit-event-post.failed"));
      await user.click(save);

      expect(updateWebhook).toHaveBeenCalledWith("w1", { url: "https://new.example.com/in", events: ["post.published"] });
      await waitFor(() => expect(screen.queryByTestId("webhook-edit-form")).not.toBeInTheDocument());
      expect(screen.getByTestId("webhook-url-display")).toHaveTextContent(/^https:\/\/new\.example\.com\/in$/);
      expect(toastSuccess).toHaveBeenCalledWith("Webhook saved.");
    });

    it("sends the events in the server's order and an emptied name as \"\"", async () => {
      vi.mocked(listWebhooks).mockResolvedValue(page([saved()]));
      vi.mocked(updateWebhook).mockResolvedValue(saved());
      const user = userEvent.setup();
      renderWithProviders(<WebhooksPanel />);

      await user.click(await screen.findByTestId("webhook-edit"));
      await user.click(screen.getByTestId("webhook-edit-event-import.completed"));
      await user.click(screen.getByTestId("webhook-edit-event-post.scheduled"));
      await user.clear(screen.getByTestId("webhook-edit-name"));
      await user.click(screen.getByTestId("webhook-edit-save"));

      expect(updateWebhook).toHaveBeenCalledWith("w1", {
        name: "", events: ["post.published", "post.failed", "post.scheduled", "import.completed"],
      });
    });

    it("a name that is still the old host follows a new URL; a typed name never moves", async () => {
      // hook()'s name is its URL's host: the server's default for a webhook added with no name.
      vi.mocked(listWebhooks).mockResolvedValue(page([hook({ id: "w1" }), hook({ id: "w2", name: "Zapier A" })]));
      vi.mocked(updateWebhook).mockImplementation(async (id) => hook({ id }));
      const user = userEvent.setup();
      renderWithProviders(<WebhooksPanel />);

      const [defaultNamed, typedName] = await screen.findAllByTestId("webhook-edit");
      await user.click(defaultNamed);
      await user.clear(screen.getByTestId("webhook-edit-url"));
      await user.type(screen.getByTestId("webhook-edit-url"), "https://new.example.com/in");
      await user.click(screen.getByTestId("webhook-edit-save"));
      expect(updateWebhook).toHaveBeenLastCalledWith("w1", { url: "https://new.example.com/in", name: "" });
      await waitFor(() => expect(screen.queryByTestId("webhook-edit-form")).not.toBeInTheDocument());

      // Same host: the default name already fits, so it is not sent.
      await user.click(screen.getAllByTestId("webhook-edit")[0]);
      await user.clear(screen.getByTestId("webhook-edit-url"));
      await user.type(screen.getByTestId("webhook-edit-url"), "https://hooks.example.com/other");
      await user.click(screen.getByTestId("webhook-edit-save"));
      expect(updateWebhook).toHaveBeenLastCalledWith("w1", { url: "https://hooks.example.com/other" });
      await waitFor(() => expect(screen.queryByTestId("webhook-edit-form")).not.toBeInTheDocument());

      await user.click(typedName);
      await user.clear(screen.getByTestId("webhook-edit-url"));
      await user.type(screen.getByTestId("webhook-edit-url"), "https://new.example.com/in");
      await user.click(screen.getByTestId("webhook-edit-save"));
      expect(updateWebhook).toHaveBeenLastCalledWith("w2", { url: "https://new.example.com/in" });
    });

    it("a refused save is worded by its code and keeps the form open with what was typed", async () => {
      vi.mocked(listWebhooks).mockResolvedValue(page([saved()]));
      vi.mocked(updateWebhook).mockRejectedValue(
        new ApiError(422, { code: "private_address", message: "server words" }, { endpoint: "/api/webhooks/w1", method: "PATCH" }),
      );
      const user = userEvent.setup();
      renderWithProviders(<WebhooksPanel />);

      await user.click(await screen.findByTestId("webhook-edit"));
      await user.clear(screen.getByTestId("webhook-edit-url"));
      await user.type(screen.getByTestId("webhook-edit-url"), "https://10.0.0.1/in");
      await user.click(screen.getByTestId("webhook-edit-save"));

      await waitFor(() => expect(toastError).toHaveBeenCalledWith(expect.stringContaining("private or local address")));
      expect(screen.getByTestId("webhook-edit-form")).toBeInTheDocument();
      expect(screen.getByTestId("webhook-edit-url")).toHaveValue("https://10.0.0.1/in");
      expect(screen.getByTestId("webhook-edit-save")).toBeEnabled();
      expect(toastSuccess).not.toHaveBeenCalled();
    });

    it("Cancel restores the read view and drops what was typed", async () => {
      vi.mocked(listWebhooks).mockResolvedValue(page([saved()]));
      const user = userEvent.setup();
      renderWithProviders(<WebhooksPanel />);

      await user.click(await screen.findByTestId("webhook-edit"));
      await user.type(screen.getByTestId("webhook-edit-url"), "/more");
      await user.click(screen.getByTestId("webhook-edit-cancel"));

      expect(screen.queryByTestId("webhook-edit-form")).not.toBeInTheDocument();
      expect(screen.getByTestId("webhook-url-display")).toHaveTextContent(/^https:\/\/hooks\.example\.com\/in$/);
      await user.click(screen.getByTestId("webhook-edit"));
      expect(screen.getByTestId("webhook-edit-url")).toHaveValue("https://hooks.example.com/in");
      expect(updateWebhook).not.toHaveBeenCalled();
    });
  });
});
