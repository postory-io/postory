import { makePost } from "@/test/factories/posts";
import { getPost } from "@/services/posts";
/**
 * The calendar card's ⋯ menu offers "Edit on Facebook" for a live Page post the
 * delivery says may be edited (S5-T3 E), with the posts list's own dialog;
 * never on a network that edits nothing, never where the delivery says not.
 */
import { beforeEach, describe, expect, test, vi } from "vitest";
import userEvent from "@testing-library/user-event";

import { calendarPostItem } from "@/test/factories/calendar";
import { networksCatalog } from "@/test/factories/networks";
import { renderWithProviders, screen, waitFor } from "@/test/render";
import { setNetworksCatalog } from "@/lib/networkLimits";
import type { PlatformDelivery } from "@/services/platformDeletions";
import type { CalendarPostItem } from "@/types/calendar";

import { takePublishIntent } from "./publishIntent";
import { CardActionsMenu } from "./CardActionsMenu";

const api = vi.hoisted(() => ({ getPlatformDeletions: vi.fn(), getReviewRequest: vi.fn() }));
vi.mock("@/services/postReview", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/postReview")>()),
  getReviewRequest: api.getReviewRequest,
}));
vi.mock("@/services/platformDeletions", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/platformDeletions")>()),
  getPlatformDeletions: api.getPlatformDeletions,
}));
vi.mock("@/services/posts", () => ({ duplicatePost: vi.fn(), getPost: vi.fn() }));
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

beforeEach(() => {
  vi.mocked(getPost).mockResolvedValue(makePost());
  setNetworksCatalog(networksCatalog());
  api.getPlatformDeletions.mockReset();
  api.getReviewRequest.mockReset();
  api.getReviewRequest.mockResolvedValue(null);
});

const published = (o: Partial<CalendarPostItem> = {}) => calendarPostItem({
  id: "sp-1", status: "published", hasPlatformIds: true,
  socialConnectionPlatform: "facebook", socialConnectionUsername: "Reverie.studio", ...o,
});

const delivery = (o: Partial<PlatformDelivery> = {}): PlatformDelivery => ({
  delivery_kind: "scheduled", delivery_id: "sp-1", connection_id: "c-1", platform: "facebook", username: "Reverie.studio",
  capability: "available", status: "published", parts_total: 1, parts_deleted: 0, failure_code: null,
  edit_capability: "available", text: "Live text", ...o,
});

function menu(item: CalendarPostItem) {
  return renderWithProviders(<CardActionsMenu item={item} onOpen={vi.fn()} onLabelsChange={vi.fn()} />);
}

describe("Edit on the platform", () => {
  test("a live Page post opens the edit dialog with its live text", async () => {
    api.getPlatformDeletions.mockResolvedValue([delivery()]);
    menu(published());

    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    const row = await screen.findByTestId("card-menu-edit-platform");
    expect(row).toHaveTextContent(/^Edit on Facebook$/);

    await userEvent.click(row);
    expect(await screen.findByDisplayValue("Live text")).toBeInTheDocument();
  });

  test("no row where the delivery may not be edited (lost access, reconnect)", async () => {
    api.getPlatformDeletions.mockResolvedValue([delivery({ edit_capability: "not_available_yet" })]);
    const item = published();
    menu(item);

    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    await waitFor(() => expect(api.getPlatformDeletions).toHaveBeenCalledWith(item.postId));
    expect(screen.queryByTestId("card-menu-edit-platform")).toBeNull();
  });

  test("a post just deleted from its platform offers no Edit on reopen", async () => {
    api.getPlatformDeletions.mockResolvedValue([delivery()]);
    const item = published();
    const view = menu(item);

    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    expect(await screen.findByTestId("card-menu-edit-platform")).toBeInTheDocument();
    await userEvent.keyboard("{Escape}");

    // Delete from Facebook ran: the feed repaints the card as deleted.
    view.rerender(<CardActionsMenu item={{ ...item, platformDeleted: true }} onOpen={vi.fn()} onLabelsChange={vi.fn()} />);
    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    expect(await screen.findByTestId("card-menu-open")).toBeInTheDocument();
    expect(screen.queryByTestId("card-menu-edit-platform")).toBeNull();
    expect(screen.queryByTestId("card-menu-delete-platform")).toBeNull();
  });

  test("a network that edits nothing reads no deliveries and offers no row", async () => {
    menu(published({ socialConnectionPlatform: "x", socialConnectionUsername: "tester" }));

    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    expect(screen.queryByTestId("card-menu-edit-platform")).toBeNull();
    expect(api.getPlatformDeletions).not.toHaveBeenCalled();
  });
});

describe("Publish now on a scheduled card", () => {
  const scheduled = () => calendarPostItem({ id: "sp-2", status: "pending", mode: "auto" });

  test("a post its client has not approved asks first; Continue opens Publish now?", async () => {
    api.getReviewRequest.mockResolvedValue({ status: "waiting", changed_since: false, decided_at: null });
    const item = scheduled();
    menu(item);

    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    await userEvent.click(await screen.findByTestId("card-menu-publish-now"));

    expect(await screen.findByTestId("client-review-confirm")).toHaveTextContent("The client hasn't approved this yet");
    expect(api.getReviewRequest).toHaveBeenCalledWith(item.postId);
    expect(screen.queryByText("Publish now?")).toBeNull();

    await userEvent.click(screen.getByTestId("client-review-confirm-continue"));
    expect(await screen.findByText("Publish now?")).toBeInTheDocument();
  });

  test("the card counts its menu open until the confirm closes, so no hover peek covers it", async () => {
    api.getReviewRequest.mockResolvedValue({ status: "changes_requested", changed_since: false, decided_at: null });
    const onOpenChange = vi.fn();
    renderWithProviders(<CardActionsMenu item={scheduled()} onOpen={vi.fn()} onLabelsChange={vi.fn()} onOpenChange={onOpenChange} />);

    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    await userEvent.click(await screen.findByTestId("card-menu-publish-now"));
    expect(await screen.findByTestId("client-review-confirm")).toHaveTextContent("The client asked for changes");
    expect(onOpenChange).not.toHaveBeenCalledWith(false);

    await userEvent.click(screen.getByRole("button", { name: "Not now" }));
    await waitFor(() => expect(onOpenChange).toHaveBeenLastCalledWith(false));
    expect(screen.queryByText("Publish now?")).toBeNull();
  });

  test("one post queued on several accounts opens its composer under Publish now", async () => {
    const onOpen = vi.fn();
    const first = scheduled();
    const item = { ...first, rows: [first, { ...first, id: "sp-3", socialConnectionId: "conn-b" }] };
    renderWithProviders(<CardActionsMenu item={item} onOpen={onOpen} onLabelsChange={vi.fn()} />);

    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    await userEvent.click(await screen.findByTestId("card-menu-publish-now"));

    expect(onOpen).toHaveBeenCalledTimes(1);
    expect(takePublishIntent(item.postId)).toBe(true);
  });

  test("no review request: Publish now? opens at once", async () => {
    menu(scheduled());

    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    await userEvent.click(await screen.findByTestId("card-menu-publish-now"));

    expect(await screen.findByText("Publish now?")).toBeInTheDocument();
    expect(screen.queryByTestId("client-review-confirm")).toBeNull();
  });
});
