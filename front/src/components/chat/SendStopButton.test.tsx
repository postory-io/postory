/** The composer's send / stop button: a repeated click on Send
 * lands on Stop within STOP_ARM_DELAY_MS and must not cancel the run it started;
 * a deliberate Stop after that, or on a button mounted mid-run, still stops. */
import { act, fireEvent, render, screen } from "@testing-library/react";
import { IntlProvider } from "react-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import enMessages from "@/locales/en.json";

import { SendStopButton, STOP_ARM_DELAY_MS } from "./SendStopButton";

function Composer({ isLoading, isStopping = false, onSubmit, onStop }: { isLoading: boolean; isStopping?: boolean; onSubmit: () => void; onStop: () => void }) {
  return (
    <IntlProvider locale="en" messages={enMessages}>
      <SendStopButton isLoading={isLoading} isStopping={isStopping} disabled={false} onClick={isLoading ? onStop : onSubmit} />
    </IntlProvider>
  );
}

describe("SendStopButton", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("ignores a click on Stop right after Send, then stops once armed", () => {
    const onSubmit = vi.fn();
    const onStop = vi.fn();
    const { rerender } = render(<Composer isLoading={false} onSubmit={onSubmit} onStop={onStop} />);
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    expect(onSubmit).toHaveBeenCalledOnce();

    rerender(<Composer isLoading onSubmit={onSubmit} onStop={onStop} />);
    const stop = screen.getByRole("button", { name: "Stop" });
    expect(stop).toHaveAttribute("aria-disabled", "true");
    act(() => vi.advanceTimersByTime(900));
    fireEvent.click(stop);
    expect(onStop).not.toHaveBeenCalled();

    act(() => vi.advanceTimersByTime(STOP_ARM_DELAY_MS - 900));
    expect(stop).not.toHaveAttribute("aria-disabled");
    fireEvent.click(stop);
    expect(onStop).toHaveBeenCalledOnce();
    expect(onSubmit).toHaveBeenCalledOnce();
  });

  it("is armed at once when it mounts mid-run (a reload during a run)", () => {
    const onStop = vi.fn();
    render(<Composer isLoading onSubmit={vi.fn()} onStop={onStop} />);
    const stop = screen.getByRole("button", { name: "Stop" });
    expect(stop).not.toHaveAttribute("aria-disabled");
    fireEvent.click(stop);
    expect(onStop).toHaveBeenCalledOnce();
  });

  it("guards each new run, not only the first", () => {
    const onStop = vi.fn();
    const onSubmit = vi.fn();
    const { rerender } = render(<Composer isLoading onSubmit={onSubmit} onStop={onStop} />);
    rerender(<Composer isLoading={false} onSubmit={onSubmit} onStop={onStop} />);
    rerender(<Composer isLoading onSubmit={onSubmit} onStop={onStop} />);
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(onStop).not.toHaveBeenCalled();
    act(() => vi.advanceTimersByTime(STOP_ARM_DELAY_MS));
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(onStop).toHaveBeenCalledOnce();
  });

  // From the Stop click until the turn closes it says so, and a second click sends nothing.
  it("reads Stopping… with a spinner until the turn closes, and takes no second Stop", () => {
    const onStop = vi.fn();
    const onSubmit = vi.fn();
    const { rerender } = render(<Composer isLoading isStopping onSubmit={onSubmit} onStop={onStop} />);
    expect(screen.getByTestId("chat-stopping")).toHaveTextContent("Stopping…");
    const button = screen.getByRole("button", { name: "Stopping…" });
    expect(button).toHaveAttribute("aria-disabled", "true");
    fireEvent.click(button);
    expect(onStop).not.toHaveBeenCalled();

    rerender(<Composer isLoading={false} isStopping onSubmit={onSubmit} onStop={onStop} />);
    expect(screen.queryByTestId("chat-stopping")).toBeNull();
    expect(screen.getByRole("button", { name: "Send message" })).toBeInTheDocument();
  });
});
