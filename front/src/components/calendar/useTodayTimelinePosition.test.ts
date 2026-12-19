import { afterEach, describe, expect, it, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";

import { OPENING_HOUR_EMPTY, openingHour, scrollMainToHour, useTodayTimelinePosition } from "./useTodayTimelinePosition";

describe("where a Week, or a Day that is not today, opens", () => {
  it("an hour above the period's earliest post", () => {
    expect(openingHour(["14:30:00", "09:15:00", "18:00:00"])).toBe(8);
    expect(openingHour(["00:20:00"])).toBe(0);
    expect(openingHour([null, "11:00:00"])).toBe(10);
  });

  it("at 8 AM with nothing planned", () => {
    expect(openingHour([])).toBe(OPENING_HOUR_EMPTY);
    expect(OPENING_HOUR_EMPTY).toBe(8);
  });
});

describe("Today's settled entry position", () => {
  afterEach(() => {
    document.body.innerHTML = "";
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it.each([
    [new Date(2026, 10, 27, 14, 30), "2026-11-27", "2026-11-27|13"],
    [new Date(2026, 10, 28, 0, 30), "2026-11-28", "2026-11-27|23"],
  ] as const)("waits for the header's final height at %s and preserves the preceding hour", (now, date, preceding) => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(now);
    document.body.innerHTML = `<main id="main-content"></main>
      <header id="calendar-sticky-header"></header>
      <section><div data-timeline-hour="${preceding}"></div></section>`;
    const main = document.getElementById("main-content")!;
    main.scrollTo = vi.fn();
    main.getBoundingClientRect = () => ({ top: 100 }) as DOMRect;
    document.querySelector<HTMLElement>("[data-timeline-hour]")!.getBoundingClientRect = () => ({ top: 900 }) as DOMRect;
    const header = document.getElementById("calendar-sticky-header")!;
    let headerHeight = 48;
    Object.defineProperty(header, "offsetHeight", { get: () => headerHeight });
    let frame: FrameRequestCallback | undefined;
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => { frame = callback; return 1; });
    vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});
    const { result, rerender } = renderHook(({ hour }) => useTodayTimelinePosition(date, true, false, hour, "all"), {
      initialProps: { hour: now.getHours() },
    });
    result.current.sectionRef.current = document.querySelector("section");
    expect(main.scrollTo).not.toHaveBeenCalled();
    // The parent's status-count effect adds its empty-filter notice.
    headerHeight = 94;
    act(() => frame!(0));
    expect(main.scrollTo).toHaveBeenCalledExactlyOnceWith({ top: 698, behavior: "auto" });
    rerender({ hour: now.getHours() + 1 });
    expect(main.scrollTo).toHaveBeenCalledTimes(1);
  });
});

describe("scrollMainToHour", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("brings the hour's first slot (or the next one shown) under the controls row", () => {
    document.body.innerHTML = `
      <main id="main-content"></main>
      <section id="grid">
        <div data-testid="calendar-slot" data-hour="10"></div>
      </section>`;
    const main = document.getElementById("main-content")!;
    const slot = document.querySelector<HTMLElement>("[data-hour='10']")!;
    slot.getBoundingClientRect = () => ({ top: 900 }) as DOMRect;
    main.getBoundingClientRect = () => ({ top: 100 }) as DOMRect;
    main.scrollTo = vi.fn() as never;
    expect(scrollMainToHour(document.getElementById("grid"), 9)).toBe(true);
    // 900 − (100 + 0 header + 8) = 792 below where it now sits.
    expect(main.scrollTo).toHaveBeenCalledWith({ top: 792, behavior: "auto" });
  });

  it("lands the hour below the controls row and the Week's sticky day row, not under them", () => {
    document.body.innerHTML = `
      <main id="main-content"></main>
      <header id="calendar-sticky-header"></header>
      <section id="grid">
        <div data-calendar-day-row></div>
        <div data-testid="calendar-slot" data-hour="10"></div>
      </section>`;
    const main = document.getElementById("main-content")!;
    const height = (el: Element, px: number) => Object.defineProperty(el, "offsetHeight", { value: px });
    height(document.getElementById("calendar-sticky-header")!, 48);
    height(document.querySelector("[data-calendar-day-row]")!, 52);
    document.querySelector<HTMLElement>("[data-hour='10']")!.getBoundingClientRect = () => ({ top: 900 }) as DOMRect;
    main.getBoundingClientRect = () => ({ top: 100 }) as DOMRect;
    main.scrollTo = vi.fn() as never;
    expect(scrollMainToHour(document.getElementById("grid"), 10)).toBe(true);
    // 900 − (100 + 48 controls + 52 day row + 8) = 692.
    expect(main.scrollTo).toHaveBeenCalledWith({ top: 692, behavior: "auto" });
  });

  it("does nothing without a grid", () => {
    expect(scrollMainToHour(null, 9)).toBe(false);
  });
});
