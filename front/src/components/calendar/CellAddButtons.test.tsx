import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, renderWithProviders, screen, within } from "@/test/render";
import { CellAddButtons } from "./CellAddButtons";

const gate = vi.hoisted(() => ({ locked: false }));
vi.mock("@/contexts/CalendarGateContext", () => ({
  useCalendarGate: () => gate,
}));

function tap(el: Element, pointerType = "touch", dx = 0) {
  fireEvent.pointerDown(el, { pointerType, pointerId: 1, clientX: 10, clientY: 10 });
  fireEvent.pointerUp(el, { pointerType, pointerId: 1, clientX: 10 + dx, clientY: 10 });
}

function grid(onAddPost = vi.fn()) {
  renderWithProviders(
    <div>
      {["a", "b"].map((k) => (
        <div key={k} data-testid={`cell-${k}`} className="group/slot relative">
          <button type="button" data-testid={`card-${k}`}>card</button>
          <CellAddButtons onAddPost={() => onAddPost(k)} />
        </div>
      ))}
      <div data-testid="outside">outside</div>
    </div>
  );
  const adds = screen.getAllByTestId("calendar-cell-add");
  return { onAddPost, a: adds[0], b: adds[1] };
}

describe("CellAddButtons tap reveal", () => {
  it("a touch tap on a cell's empty area shows that cell's buttons only", () => {
    const { a, b } = grid();
    expect(a).not.toHaveAttribute("data-active");
    tap(screen.getByTestId("cell-a"));
    expect(a).toHaveAttribute("data-active", "true");
    expect(b).not.toHaveAttribute("data-active");
  });

  it("tapping another cell moves it; a press outside clears it", () => {
    const { a, b } = grid();
    tap(screen.getByTestId("cell-a"));
    tap(screen.getByTestId("cell-b"));
    expect(a).not.toHaveAttribute("data-active");
    expect(b).toHaveAttribute("data-active", "true");
    fireEvent.pointerDown(screen.getByTestId("outside"), { pointerType: "touch" });
    expect(b).not.toHaveAttribute("data-active");
  });

  it("ignores a mouse click, a swipe and a tap on a card", () => {
    const { a } = grid();
    tap(screen.getByTestId("cell-a"), "mouse");
    tap(screen.getByTestId("cell-a"), "touch", 40);
    tap(screen.getByTestId("card-a"));
    expect(a).not.toHaveAttribute("data-active");
  });

  it("the reveal tap's own click does not press the button under the finger", () => {
    const now = vi.spyOn(performance, "now").mockReturnValue(1000);
    const { a, onAddPost } = grid();
    tap(screen.getByTestId("cell-a"));
    fireEvent.click(screen.getAllByRole("button", { name: "Add post" })[0]);
    expect(onAddPost).not.toHaveBeenCalled();
    expect(a).toHaveAttribute("data-active", "true");
    now.mockRestore();
  });

  it("+ Post, pressed after the reveal, runs that cell's handler and clears it", () => {
    const now = vi.spyOn(performance, "now").mockReturnValue(1000);
    const { a, onAddPost } = grid();
    tap(screen.getByTestId("cell-a"));
    now.mockReturnValue(2000);
    fireEvent.click(screen.getAllByRole("button", { name: "Add post" })[0]);
    expect(onAddPost).toHaveBeenCalledWith("a");
    expect(a).not.toHaveAttribute("data-active");
    now.mockRestore();
  });

  it("renders nothing when the calendar is locked", () => {
    gate.locked = true;
    renderWithProviders(<div><CellAddButtons onAddPost={vi.fn()} /></div>);
    expect(screen.queryByTestId("calendar-cell-add")).toBeNull();
    gate.locked = false;
  });
});


describe("CellAddButtons minute picker", () => {
  // Past the reveal tap's guard window the tests above left at 1000-2000 (a fast run's real clock falls inside it).
  beforeEach(() => void vi.spyOn(performance, "now").mockReturnValue(10_000));
  afterEach(() => vi.restoreAllMocks());

  function hour(now = new Date("2026-11-02T18:00:00")) {
    const onAddPost = vi.fn<(time?: string) => void>();
    renderWithProviders(
      <div className="group/slot relative">
        <CellAddButtons
          slot={{ date: "2026-11-02", hour: 19, now }}
          onAddPost={onAddPost}
        />
      </div>
    );
    return { onAddPost };
  }

  it("selects a precise minute for the new post", () => {
    const { onAddPost } = hour();
    fireEvent.click(screen.getByRole("button", { name: "Choose time for post" }));
    const picker = within(screen.getByRole("dialog", { name: "Add post" }));
    expect(picker.getAllByRole("button")).toHaveLength(6);
    fireEvent.click(picker.getByRole("button", { name: "7:30 PM" }));
    expect(onAddPost).toHaveBeenCalledExactlyOnceWith("19:30");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("disables elapsed minutes in a current hour", () => {
    hour(new Date("2026-11-02T19:25:00"));
    fireEvent.click(screen.getByRole("button", { name: "Choose time for post" }));
    const picker = within(screen.getByRole("dialog"));
    for (const minute of ["00", "10", "20"]) {
      expect(picker.getByRole("button", { name: `7:${minute} PM` })).toBeDisabled();
    }
    expect(picker.getByRole("button", { name: "7:30 PM" })).toBeEnabled();
  });

  it("stays open while the pointer crosses from the button to the picker, and closes once it leaves both", () => {
    vi.useFakeTimers();
    try {
      hour();
      const group = screen.getByRole("button", { name: /^Add post$/ }).parentElement!;
      fireEvent.pointerEnter(group, { pointerType: "mouse" });
      const picker = screen.getByRole("dialog", { name: "Add post" });
      fireEvent.pointerLeave(group, { pointerType: "mouse" });
      act(() => { vi.advanceTimersByTime(250); });
      expect(screen.getByRole("dialog", { name: "Add post" })).toBe(picker);
      fireEvent.pointerEnter(picker, { pointerType: "mouse" });
      act(() => { vi.advanceTimersByTime(1000); });
      expect(screen.getByRole("dialog", { name: "Add post" })).toBeInTheDocument();
      fireEvent.pointerLeave(picker, { pointerType: "mouse" });
      act(() => { vi.advanceTimersByTime(400); });
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("preserves the main button action", () => {
    const { onAddPost } = hour();
    fireEvent.click(screen.getByRole("button", { name: /^Add post$/ }));
    expect(onAddPost).toHaveBeenCalledExactlyOnceWith(undefined);
  });
});
