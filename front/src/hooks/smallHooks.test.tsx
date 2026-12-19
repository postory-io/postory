/**
 * The small shared hooks. Each one is tiny; each one is also load-bearing for a
 * class of bug that only shows up in production:
 *
 *  - `useClientNow` returns `null` on the first render ON PURPOSE — reading the
 *    wall clock during hydration is a guaranteed server/client mismatch.
 *  - `useIsMobile` returns `undefined` before it has measured; callers that
 *    treat that as `false` render the desktop layout on a phone for one frame.
 *  - `useSidebarState` closes the phone drawer when the window grows to desktop.
 */
import { act, fireEvent, render, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { installFakeRaf } from "@/test/fakes/browser";
import { advance, freezeAt } from "@/test/support/time";

import { useChatMessage } from "./chat/useChatMessage";
import { useClientNow } from "./useClientNow";
import { IsMobileOverrideProvider, useIsMobile } from "./useIsMobile";
import { useSidebarState } from "./useSidebarState";
import { useTextSelection } from "./useTextSelection";

/** jsdom fixes matchMedia to matches:false; drive the breakpoint via innerWidth. */
function setViewportWidth(width: number) {
  Object.defineProperty(window, "innerWidth", { value: width, configurable: true });
}

describe("useClientNow", () => {
  let clock: ReturnType<typeof freezeAt>;
  beforeEach(() => {
    clock = freezeAt();
  });
  afterEach(() => clock.restore());

  it("renders null first so SSR and hydration agree on 'nothing is past yet'", () => {
    // The FIRST render is the one that has to match the server's output, and
    // renderHook has already flushed effects by the time it returns — so the
    // value is recorded from inside the render itself.
    const seen: (Date | null)[] = [];
    function Probe() {
      seen.push(useClientNow(0));
      return null;
    }
    render(<Probe />);

    expect(seen[0]).toBeNull();
    expect(seen.at(-1)).toBeInstanceOf(Date);
  });

  it("resolves the clock after mount and keeps it live every minute", async () => {
    const { result } = renderHook(() => useClientNow());
    await act(async () => {
      await advance(0);
    });
    const first = result.current;
    expect(first).toBeInstanceOf(Date);

    await act(async () => {
      await advance(60_000);
    });
    expect(result.current!.getTime()).toBe(first!.getTime() + 60_000);
  });

  it("resolves once and starts no interval when ticking is switched off", async () => {
    const { result } = renderHook(() => useClientNow(0));
    await act(async () => {
      await advance(0);
    });
    const first = result.current;

    await act(async () => {
      await advance(10 * 60_000);
    });
    expect(result.current).toBe(first);
  });

  it("clears its interval on unmount", async () => {
    const { unmount } = renderHook(() => useClientNow());
    await act(async () => {
      await advance(0);
    });

    unmount();
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe("useIsMobile", () => {
  it("is undefined until it has measured — callers must not read it as 'desktop'", () => {
    // A phone that renders the desktop layout for one frame is a visible jump,
    // so the unknown state has to be distinguishable from `false`.
    setViewportWidth(400);
    const seen: (boolean | undefined)[] = [];
    function Probe() {
      seen.push(useIsMobile());
      return null;
    }
    render(<Probe />);

    expect(seen[0]).toBeUndefined();
    expect(seen.at(-1)).toBe(true);
  });

  it.each([
    [767, true],
    [768, false],
  ])("width %i is mobile: %s — the boundary is exclusive", async (width, expected) => {
    setViewportWidth(width);
    const { result } = renderHook(() => useIsMobile());

    await waitFor(() => expect(result.current).toBe(expected));
  });

  it("honours an explicit override without touching matchMedia", () => {
    setViewportWidth(1440);
    const spy = vi.spyOn(window, "matchMedia");

    const { result } = renderHook(() => useIsMobile(), {
      wrapper: ({ children }) => (
        <IsMobileOverrideProvider value>{children}</IsMobileOverrideProvider>
      ),
    });

    expect(result.current).toBe(true);
    expect(spy).not.toHaveBeenCalled();
  });
});

describe("useSidebarState", () => {
  it("closes the mobile drawer when the window grows to desktop width", async () => {
    setViewportWidth(400);
    const { result } = renderHook(() => useSidebarState());
    act(() => result.current.setMobileOpen(true));
    expect(result.current.isMobileOpen).toBe(true);

    setViewportWidth(1024);
    await act(async () => {
      window.dispatchEvent(new Event("resize"));
    });

    expect(result.current.isMobileOpen).toBe(false);
  });

  it("leaves the drawer open while still on a phone", async () => {
    setViewportWidth(400);
    const { result } = renderHook(() => useSidebarState());
    act(() => result.current.setMobileOpen(true));

    await act(async () => {
      window.dispatchEvent(new Event("resize"));
    });

    expect(result.current.isMobileOpen).toBe(true);
  });
});

describe("useTextSelection", () => {
  let raf: ReturnType<typeof installFakeRaf>;
  let view: ReturnType<typeof renderHook<ReturnType<typeof useTextSelection>, unknown>>;

  /** The hook's current value — it changes on every render, so re-read it. */
  const state = () => view.result.current;

  /**
   * The hook only needs two ref objects pointing at real DOM, so the card is
   * built by hand rather than through a probe component — no render-phase
   * assignment, and the events are dispatched on the same nodes the app uses.
   */
  function setup() {
    raf = installFakeRaf();
    const card = document.createElement("div");
    card.innerHTML = `
      <textarea>hello brave world</textarea>
      <button data-floating-edit-button type="button">edit</button>
      <span data-testid="elsewhere">elsewhere</span>
    `;
    document.body.appendChild(card);
    const textarea = card.querySelector("textarea")!;
    view = renderHook(() =>
      useTextSelection({ current: textarea }, { current: card }),
    );
    return {
      textarea,
      editButton: card.querySelector("[data-floating-edit-button]")!,
      elsewhere: card.querySelector("[data-testid='elsewhere']")!,
    };
  }

  function selectInTextarea(
    textarea: HTMLTextAreaElement,
    start: number,
    end: number,
    clientY = 200,
  ) {
    fireEvent.mouseDown(textarea);
    textarea.setSelectionRange(start, end);
    act(() => {
      fireEvent.mouseUp(document, { clientX: 120, clientY });
      raf.flushRaf();
    });
  }

  it("captures a dragged selection and places the button above the cursor", () => {
    const { textarea } = setup();

    selectInTextarea(textarea, 6, 11, 200);

    expect(state().selectedText).toBe("brave");
    expect(state().rect).toEqual({ top: 164, left: 120, width: 0 });
  });

  it("clears a collapsed selection — a plain click is not a selection", () => {
    const { textarea } = setup();
    selectInTextarea(textarea, 6, 11);

    selectInTextarea(textarea, 3, 3);
    expect(state().selectedText).toBe("");
    expect(state().rect).toBeNull();
  });

  it("keeps the selection when the next click is the floating edit button itself", () => {
    // Clicking the button IS the point of the selection; clearing here would
    // make the affordance unusable.
    const { textarea, editButton } = setup();
    selectInTextarea(textarea, 6, 11);

    act(() => {
      fireEvent.mouseDown(editButton);
    });

    expect(state().selectedText).toBe("brave");
  });

  it("clears when the user clicks anywhere else", () => {
    const { textarea, elsewhere } = setup();
    selectInTextarea(textarea, 6, 11);

    act(() => {
      fireEvent.mouseDown(elsewhere);
    });

    expect(state().selectedText).toBe("");
  });

  it("clearSelection also collapses the caret, so the highlight disappears", () => {
    const { textarea } = setup();
    selectInTextarea(textarea, 6, 11);

    act(() => state().clearSelection());

    expect(state().selectedText).toBe("");
    expect(state().rect).toBeNull();
    expect(textarea.selectionStart).toBe(textarea.selectionEnd);
  });

  it("ignores a mouseup whose drag started outside the textarea", () => {
    const { textarea, elsewhere } = setup();

    fireEvent.mouseDown(elsewhere);
    textarea.setSelectionRange(6, 11);
    act(() => {
      fireEvent.mouseUp(document, { clientX: 10, clientY: 10 });
      raf.flushRaf();
    });

    expect(state().selectedText).toBe("");
  });
});

describe("useChatMessage", () => {
  // Quoting is how a user points the assistant at one paragraph of a long
  // draft. Every line needs the marker or the model reads the tail as new
  // instructions rather than as quoted material.
  const quote = (existing: string, selection: string) => {
    const { result } = renderHook(() => useChatMessage());
    if (existing) act(() => result.current.setChatMessage(existing));
    act(() => result.current.handleQuoteText(selection));
    return result.current.chatMessage;
  };

  it("prefixes every line of the selection and leaves the cursor on a new one", () => {
    expect(quote("", "a\nb")).toBe("> a\n> b\n");
  });

  it("keeps what the user already typed, separated by a blank line", () => {
    expect(quote("my note  \n\n", "a")).toBe("my note\n\n> a\n");
  });

  it("prefixes blank lines inside the selection too", () => {
    // An unprefixed empty line ends the markdown blockquote, so the rest of the
    // selection renders as the user's own words.
    expect(quote("", "a\n\nb")).toBe("> a\n> \n> b\n");
  });
});
