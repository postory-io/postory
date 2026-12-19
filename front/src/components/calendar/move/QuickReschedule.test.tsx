/**
 * Quick Reschedule keeps the instant it was set from (Codex):
 * the second of an autumn repeated wall time stays the second, never
 * the first an hour earlier.
 */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { renderWith } from "@/test/render/providers";
import { calendarPostItem } from "@/test/factories/calendar";
import { getAccountSlots } from "@/services/accountSlots";

import { QuickReschedule } from "./QuickReschedule";

vi.mock("@/services/accountSlots", () => ({ getAccountSlots: vi.fn() }));

describe("Quick Reschedule across a clock change", () => {
  it("saves the queue slot's own instant, the second 02:30 included", async () => {
    // 01:30Z is the later of the two wall times the autumn change repeats (Warsaw 02:30, Kyiv 03:30).
    const winter = new Date("2027-10-31T01:30:00Z").toISOString();
    vi.mocked(getAccountSlots).mockResolvedValue({
      connection_id: "c1", slots: [], source: "user", tz: "UTC", upcoming: [winter], free: [],
    } as never);
    const onMove = vi.fn(async () => true);
    const item = calendarPostItem({ id: "solo", socialConnectionId: "c1", scheduledAt: "2027-10-20T09:00:00.000Z" });
    renderWith(<QuickReschedule item={item} onMove={onMove} onClose={vi.fn()} />);
    const form = screen.getByTestId("quick-reschedule");
    await userEvent.click(await within(form).findByTestId("quick-reschedule-queue-slot"));
    await userEvent.click(within(form).getByTestId("quick-reschedule-submit"));
    await waitFor(() => expect(onMove).toHaveBeenCalledTimes(1));
    expect((onMove.mock.calls[0] as unknown as [Date])[0].toISOString()).toBe(winter);
  });
});
