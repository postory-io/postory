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
import { PostPeek } from "../move/PostPeek";
import { CardActionsMenu } from "./CardActionsMenu";

const api = vi.hoisted(() => ({ getPlatformDeletions: vi.fn(), getWaitingDeliveries: vi.fn(), stopWaiting: vi.fn(), getReviewRequest: vi.fn() }));
vi.mock("@/services/postReview", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/postReview")>()),
  getReviewRequest: api.getReviewRequest,
}));
vi.mock("@/services/platformDeletions", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/platformDeletions")>()),
  getPlatformDeletions: api.getPlatformDeletions,
  getWaitingDeliveries: api.getWaitingDeliveries,
  stopWaiting: api.stopWaiting,
}));
vi.mock("@/services/posts", () => ({ duplicatePost: vi.fn(), getPost: vi.fn() }));
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

beforeEach(() => {
  vi.mocked(getPost).mockResolvedValue(makePost());
  setNetworksCatalog(networksCatalog());
  api.getPlatformDeletions.mockReset();
  api.getWaitingDeliveries.mockReset().mockResolvedValue([]);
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

  test("a network that edits nothing and takes no comment reads no deliveries and offers no row", async () => {
    menu(published({ socialConnectionPlatform: "linkedin", socialConnectionUsername: "tester" }));

    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    expect(screen.queryByTestId("card-menu-edit-platform")).toBeNull();
    expect(api.getPlatformDeletions).not.toHaveBeenCalled();
  });
});

describe("Add a comment under a live post", () => {
  const x = (o: Partial<CalendarPostItem> = {}) => published({ socialConnectionPlatform: "x", socialConnectionUsername: "tester", ...o });
  const xDelivery = (o: Partial<PlatformDelivery> = {}) => delivery({ platform: "x", edit_capability: "unsupported", comment_capability: "available", comment_limit: 280, ...o });

  test("opens the dialog for the card's own account; the card counts its menu open until it closes", async () => {
    api.getPlatformDeletions.mockResolvedValue([xDelivery(), xDelivery({ delivery_id: "another-card" })]);
    const onOpenChange = vi.fn();
    renderWithProviders(<CardActionsMenu item={x()} onOpen={vi.fn()} onLabelsChange={vi.fn()} onOpenChange={onOpenChange} />);
    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    await userEvent.click(await screen.findByTestId("card-menu-add-comment"));

    expect(await screen.findByTestId("add-comment-text")).toBeInTheDocument();
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(onOpenChange).toHaveBeenLastCalledWith(true);
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onOpenChange).toHaveBeenLastCalledWith(false);
  });

  test("a post part-way out takes one too", async () => {
    api.getPlatformDeletions.mockResolvedValue([xDelivery({ status: "in_flight" })]);
    menu(x({ status: "publishing", hasPlatformIds: undefined, nextPart: { at: "2026-12-25T12:00:00Z", published: 1, parts: 2 } }));
    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    expect(await screen.findByTestId("card-menu-add-comment")).toHaveTextContent("Add a comment…");
  });

  test.each([
    ["still to go out", { status: "pending", hasPlatformIds: undefined }],
    ["deleted from its platform", { platformDeleted: true }],
    ["a draft", { postStatus: "draft" }],
  ] as [string, Partial<CalendarPostItem>][])("no row, no read: %s", async (_name, over) => {
    menu(x(over));
    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    expect(await screen.findByTestId("card-menu-open")).toBeInTheDocument();
    expect(screen.queryByTestId("card-menu-add-comment")).toBeNull();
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

describe("Stopping what still waits of a card going out", () => {
  const waits = { delivery_id: "t1", connection_id: "c", network: "x", username: "tester", display_name: null, what: "part", published_parts: 1, next_part_at: null };

  test("a Publish now's thread is stopped by its bare delivery id, and the feed reads again", async () => {
    api.getWaitingDeliveries.mockResolvedValue([waits, { ...waits, delivery_id: "another-card" }]);
    api.stopWaiting.mockResolvedValue({ stopped: [waits], sending: [] });
    const onChanged = vi.fn();
    const item = published({ id: "direct:t1", delivery: "direct", status: "publishing", hasPlatformIds: undefined, socialConnectionPlatform: "x" });
    renderWithProviders(<CardActionsMenu item={item} onOpen={vi.fn()} onLabelsChange={vi.fn()} onChanged={onChanged} />);
    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    await userEvent.click(await screen.findByTestId("card-menu-stop"));
    await userEvent.click(screen.getByRole("button", { name: "Stop the rest" }));
    expect(api.stopWaiting).toHaveBeenCalledWith(item.postId, ["t1"]);
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
  });

  test("the peek, a Week and Month row's only menu, offers it too", async () => {
    api.getWaitingDeliveries.mockResolvedValue([waits]);
    const onStop = vi.fn();
    const item = published({ id: "direct:t1", delivery: "direct", status: "publishing", hasPlatformIds: undefined, socialConnectionPlatform: "x" });
    const del = { kind: null, label: "", busy: false, start: vi.fn() };
    renderWithProviders(<PostPeek item={item} onOpen={vi.fn()} onStop={onStop} onDuplicate={vi.fn()} duplicateBusy={false} del={del} />);
    await userEvent.click(await screen.findByTestId("post-peek-stop"));
    expect(onStop).toHaveBeenCalledWith(waits);
  });

  test("a card still to go out reads nothing that waits", async () => {
    menu(published({ status: "pending" }));
    await userEvent.click(screen.getByTestId("card-actions-trigger"));
    expect(api.getWaitingDeliveries).not.toHaveBeenCalled();
  });
});
