/**
 * The Calendar page's status dropdown, both modes': its
 * trigger carries an alarm status's red count while another is open.
 */
import { describe, expect, it, vi } from "vitest";

import { fireEvent, renderWithProviders as render, screen } from "@/test/render";

import { StatusSwitch, type StatusOption } from "./StatusSwitch";

type V = "all" | "scheduled";
const options: StatusOption<V>[] = [
  { value: "all", label: "All" },
  { value: "scheduled", label: "Scheduled", count: 4, alarm: true },
];

describe("StatusSwitch — the dropdown's trigger", () => {
  it("carries the alarm status's red count by default (the calendar's)", () => {
    render(<StatusSwitch options={options} value="all" onChange={vi.fn()} testId="s" />);
    expect(screen.getByTestId("s-filter")).toHaveTextContent(/^All4$/);
    expect(screen.getByTestId("s-alarm")).toHaveAccessibleName("Scheduled: 4");
  });

  it("keeps that count red in the menu too", () => {
    render(<StatusSwitch options={options} value="all" onChange={vi.fn()} testId="s" />);
    fireEvent.keyDown(screen.getByTestId("s-filter"), { key: "Enter" });
    expect(screen.getByTestId("s-count-scheduled")).toHaveAttribute("data-alarm", "true");
  });
});
