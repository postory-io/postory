/** A stylesheet the network lost is asked for again; React's bare-Event rejection for it never reaches error tracking. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import analytics from "@/lib/analytics";
import { watchLostStylesheets } from "@/lib/stylesheetRetry";

const HREF = "/_next/static/chunks/03xk7wmy_p2kr.css";
const captured = analytics.captureException as unknown as ReturnType<typeof vi.fn>;
let unwatch: () => void;

function sheet(href = HREF): HTMLLinkElement {
  const link = document.createElement("link");
  link.rel = "stylesheet";
  link.href = href;
  link.dataset.precedence = "next";
  document.head.append(link);
  return link;
}

const copies = () => [...document.head.querySelectorAll<HTMLLinkElement>("link[data-retry]")];

function rejection(reason: unknown): Event {
  const event = new Event("unhandledrejection", { cancelable: true });
  Object.defineProperty(event, "reason", { value: reason });
  return event;
}

beforeEach(() => {
  vi.useFakeTimers();
  captured.mockClear();
  Object.assign(analytics, { __loaded: true });
  unwatch = watchLostStylesheets();
});

afterEach(() => {
  unwatch();
  vi.useRealTimers();
  document.head.innerHTML = "";
});

describe("watchLostStylesheets", () => {
  it("asks again at once, right after the lost link, and stops when it arrives", async () => {
    const lost = sheet();
    const next = sheet("/_next/static/chunks/other.css");
    lost.dispatchEvent(new Event("error"));

    const [copy] = copies();
    expect(copy.href).toBe(lost.href);
    expect(lost.nextSibling).toBe(copy);
    expect(copy.nextSibling).toBe(next);
    expect(copy.dataset.precedence).toBeUndefined();

    copy.dispatchEvent(new Event("load"));
    await vi.advanceTimersByTimeAsync(10_000);
    expect(copies()).toEqual([copy]);
    expect(captured).not.toHaveBeenCalled();
  });

  it("reports a sheet that never comes, once, by its path", async () => {
    sheet().dispatchEvent(new Event("error"));
    for (const wait of [700, 2000, 0]) {
      copies()[0].dispatchEvent(new Event("error"));
      await vi.advanceTimersByTimeAsync(wait);
    }

    expect(copies()).toEqual([]);
    expect(captured).toHaveBeenCalledTimes(1);
    expect(captured.mock.calls[0][1]).toMatchObject({ error_origin: "stylesheet", endpoint: HREF });
  });

  it("leaves another host's stylesheet and a failed script alone", () => {
    sheet("https://accounts.google.com/gsi/style").dispatchEvent(new Event("error"));
    const script = document.head.appendChild(document.createElement("script"));
    script.dispatchEvent(new Event("error"));
    expect(copies()).toEqual([]);
  });

  it("keeps React's rejection for a lost sheet from the listeners after it, and no other rejection", () => {
    const later = vi.fn();
    window.addEventListener("unhandledrejection", later);
    const failure = new Event("error");
    sheet().dispatchEvent(failure);
    window.dispatchEvent(rejection(failure));
    expect(later).not.toHaveBeenCalled();

    window.dispatchEvent(rejection(new Event("error")));
    window.dispatchEvent(rejection(new TypeError("network error")));
    expect(later).toHaveBeenCalledTimes(2);
    window.removeEventListener("unhandledrejection", later);
  });
});
