import { beforeEach, describe, expect, it, vi } from "vitest";
import { renderWithProviders as render, screen, userEvent, waitFor, within } from "@/test/render";
import * as service from "@/services/platformDeletions";
import type { PlatformDelivery } from "@/services/platformDeletions";
import { setReconnectHandler } from "@/components/connectors/reconnect";
import { DeleteFromPlatformDialog } from "./DeleteFromPlatformDialog";

vi.mock("@/services/platformDeletions", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/services/platformDeletions")>();
  return { ...real, getPlatformDeletions: vi.fn(), deleteFromPlatform: vi.fn() };
});
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

function delivery(over: Partial<PlatformDelivery>): PlatformDelivery {
  return {
    delivery_kind: "scheduled", delivery_id: "d1", connection_id: "c1", platform: "x", username: "alice",
    capability: "available", status: "published", parts_total: 1, parts_deleted: 0, failure_code: null, ...over,
  };
}

const x = delivery({ delivery_id: "dx", connection_id: "cx", username: "alice", parts_total: 4 });
const threads = delivery({ delivery_id: "dt", connection_id: "ct", platform: "threads", username: "bob", capability: "not_available_yet" });

beforeEach(() => { vi.clearAllMocks(); });

describe("DeleteFromPlatformDialog", () => {
  it("names the accounts, says it can't be undone, and keeps Threads out", async () => {
    vi.mocked(service.getPlatformDeletions).mockResolvedValue([x, threads]);
    vi.mocked(service.deleteFromPlatform).mockResolvedValue([{ ...x, status: "deleted", parts_deleted: 4 }, threads]);
    const onOpenChange = vi.fn();
    const onDeleted = vi.fn();
    render(<DeleteFromPlatformDialog postId="p1" open onOpenChange={onOpenChange} onDeleted={onDeleted} />);

    const dialog = await screen.findByRole("alertdialog");
    await within(dialog).findByText("@alice on X");
    expect(dialog).toHaveTextContent("Delete from X?");
    expect(dialog).toHaveTextContent("This can't be undone.");
    expect(dialog).toHaveTextContent("Every part goes, the first comment, finisher and Auto-plug reply included, newest first.");
    expect(within(dialog).getByText("Deleting from Threads isn't available yet")).toBeInTheDocument();
    const boxes = within(dialog).getAllByRole("checkbox");
    expect(boxes[0]).toBeChecked();
    expect(boxes[1]).toBeDisabled();

    await userEvent.click(within(dialog).getByRole("button", { name: "Delete from X" }));

    await waitFor(() => expect(service.deleteFromPlatform).toHaveBeenCalledWith("p1", ["dx"]));
    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false));
    expect(onDeleted).toHaveBeenCalledTimes(1);
  });

  it("reconnects the very account that must be reconnected first, and closes", async () => {
    vi.mocked(service.getPlatformDeletions).mockResolvedValue([x, { ...threads, capability: "needs_reconnect" }]);
    const opened = vi.fn();
    setReconnectHandler(opened);
    const onOpenChange = vi.fn();
    render(<DeleteFromPlatformDialog postId="p1" open onOpenChange={onOpenChange} />);

    await userEvent.click(await screen.findByRole("button", { name: "Reconnect" }));

    expect(opened).toHaveBeenCalledWith(expect.objectContaining({ tile: "threads", connectionId: "ct" }));
    expect(onOpenChange).toHaveBeenCalledWith(false);
    expect(service.deleteFromPlatform).not.toHaveBeenCalled();
    setReconnectHandler(null);
  });

  it("keeps the dialog open with the reason when a part fails", async () => {
    vi.mocked(service.getPlatformDeletions).mockResolvedValue([x]);
    vi.mocked(service.deleteFromPlatform).mockResolvedValue([
      { ...x, status: "partly_deleted", parts_deleted: 1, failure_code: "rate_limited" },
    ]);
    const onOpenChange = vi.fn();
    render(<DeleteFromPlatformDialog postId="p1" open onOpenChange={onOpenChange} />);

    const dialog = await screen.findByRole("alertdialog");
    await within(dialog).findByText("@alice on X");
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete from X" }));

    await within(dialog).findByText("1 of 4 parts deleted. X asked us to slow down. Try again in a few minutes.");
    expect(onOpenChange).not.toHaveBeenCalledWith(false);
  });

  it("sends only the ticked copy when one account holds two", async () => {
    const again = delivery({ delivery_id: "dx2", connection_id: "cx", username: "alice" });
    vi.mocked(service.getPlatformDeletions).mockResolvedValue([x, again]);
    vi.mocked(service.deleteFromPlatform).mockResolvedValue([x, { ...again, status: "deleted", parts_deleted: 1 }]);
    render(<DeleteFromPlatformDialog postId="p1" open onOpenChange={vi.fn()} />);

    const dialog = await screen.findByRole("alertdialog");
    await within(dialog).findAllByText("@alice on X");
    await userEvent.click(within(dialog).getAllByRole("checkbox")[0]);
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete from X" }));

    await waitFor(() => expect(service.deleteFromPlatform).toHaveBeenCalledWith("p1", ["dx2"]));
  });

  it("preselects only the card's account", async () => {
    const other = delivery({ delivery_id: "dy", connection_id: "cy", username: "carol", platform: "bluesky" });
    vi.mocked(service.getPlatformDeletions).mockResolvedValue([x, other]);
    render(<DeleteFromPlatformDialog postId="p1" open onOpenChange={vi.fn()} connectionId="cy" />);

    const dialog = await screen.findByRole("alertdialog");
    await within(dialog).findByText("@carol on Bluesky");
    const [first, second] = within(dialog).getAllByRole("checkbox");
    expect(first).not.toBeChecked();
    expect(second).toBeChecked();
    expect(dialog).toHaveTextContent("Delete from Bluesky?");
  });

  it("preselects only the card's delivery when its account holds two copies", async () => {
    const friday = delivery({ delivery_id: "dx-fri", connection_id: "cx", username: "alice" });
    vi.mocked(service.getPlatformDeletions).mockResolvedValue([x, friday]);
    vi.mocked(service.deleteFromPlatform).mockResolvedValue([x, { ...friday, status: "deleted", parts_deleted: 1 }]);
    render(<DeleteFromPlatformDialog postId="p1" open onOpenChange={vi.fn()} connectionId="cx" deliveryId="dx-fri" />);

    const dialog = await screen.findByRole("alertdialog");
    await within(dialog).findAllByText("@alice on X");
    const [tuesday, fri] = within(dialog).getAllByRole("checkbox");
    expect(tuesday).not.toBeChecked();
    expect(fri).toBeChecked();
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete from X" }));
    await waitFor(() => expect(service.deleteFromPlatform).toHaveBeenCalledWith("p1", ["dx-fri"]));
  });

  it("stays neutral with nothing ticked, as from a Threads card", async () => {
    const bluesky = delivery({ delivery_id: "db", connection_id: "cb", username: "carol", platform: "bluesky" });
    vi.mocked(service.getPlatformDeletions).mockResolvedValue([x, bluesky, threads]);
    render(<DeleteFromPlatformDialog postId="p1" open onOpenChange={vi.fn()} connectionId="ct" />);

    const dialog = await screen.findByRole("alertdialog");
    await within(dialog).findByText("@bob on Threads");
    expect(within(dialog).getByRole("heading")).toHaveTextContent(/^Delete from the platforms\?$/);
    expect(within(dialog).getByRole("button", { name: "Delete" })).toBeDisabled();

    await userEvent.click(within(dialog).getAllByRole("checkbox")[1]);
    expect(within(dialog).getByRole("heading")).toHaveTextContent(/^Delete from Bluesky\?$/);
  });
});
