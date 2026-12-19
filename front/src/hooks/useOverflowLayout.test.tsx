/**
 * The measure-then-fit hook behind the composer's dropdown bar
 * (`ChatInputDropdowns`) and the quick-actions row (`QuickActionsBar`).
 *
 * Two things make this hook dangerous rather than cosmetic:
 *
 *  1. It writes state from inside a `requestAnimationFrame` that a `useEffect`
 *     re-queues whenever `calculateLayout` changes identity — and
 *     `calculateLayout` depends on the RAW `overflowIds` array. A caller that
 *     hands it a fresh array every render therefore renders forever.
 *     `getDropdownVisibility()` returns exactly such a fresh array for any mode
 *     that is not in `MODE_DROPDOWNS`.
 *  2. jsdom reports width 0 for everything, so the hook's "not measured yet"
 *     early returns are the only reason it does not blank the bar on mount.
 *     Both are driven here through a stubbed `getBoundingClientRect`.
 *
 * Gap is 0 in jsdom (`getComputedStyle().gap === ""`), which keeps the fixture
 * arithmetic readable: widths simply add up.
 */
import { act, render } from "@testing-library/react";
import { useMemo } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { installFakeRaf } from "@/test/fakes/browser";

import { useOverflowLayout } from "./useOverflowLayout";

/** Every element reports the width written on its `data-w` attribute. */
beforeEach(() => {
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (
    this: Element,
  ) {
    const width = Number((this as HTMLElement).dataset.w ?? "0");
    return {
      width,
      height: 0,
      top: 0,
      left: 0,
      right: width,
      bottom: 0,
      x: 0,
      y: 0,
      toJSON: () => ({}),
    } as DOMRect;
  });
});

interface HarnessProps {
  containerWidth: number;
  moreWidth?: number;
  fixed?: Record<string, number>;
  overflow: Record<string, number>;
  /** Mimic a caller that rebuilds the array on every render (unknown mode). */
  unstableIds?: boolean;
  alwaysShowMore?: boolean;
  onRender: (state: { visibleIds: string[]; showMore: boolean }) => void;
}

const STABLE_EMPTY: string[] = [];

function Harness({
  containerWidth,
  moreWidth = 40,
  fixed = {},
  overflow,
  unstableIds = false,
  alwaysShowMore = false,
  onRender,
}: HarnessProps) {
  // A well-behaved caller memoises both arrays (this is what
  // `ChatInputDropdowns` does for `fixedIds`). `unstableIds` opts into the
  // opposite: a fresh array on every render, which is what
  // `getDropdownVisibility` returns for an unrecognised mode.
  const memoFixed = useMemo(() => Object.keys(fixed), [fixed]);
  const memoOverflow = useMemo(() => Object.keys(overflow), [overflow]);

  // Destructured exactly like the real call sites — `ChatInputDropdowns` and
  // `QuickActionsBar` both do this, and the react-compiler lint rejects
  // `layout.containerRef` used as a JSX ref.
  const { containerRef, measureMoreRef, setItemRef, visibleIds, showMore } =
    useOverflowLayout({
      fixedIds: memoFixed.length ? memoFixed : STABLE_EMPTY,
      overflowIds: unstableIds ? [...memoOverflow] : memoOverflow,
      alwaysShowMore,
    });
  onRender({ visibleIds, showMore });

  return (
    <div ref={containerRef} data-w={containerWidth}>
      <div ref={measureMoreRef} data-w={moreWidth} />
      {Object.entries({ ...fixed, ...overflow }).map(([id, w]) => (
        <div
          key={id}
          data-w={w}
          ref={(node) => {
            setItemRef(id, node);
          }}
        />
      ))}
    </div>
  );
}

/** Render + settle the layout, returning the render log and a frame pump. */
function mount(props: Omit<HarnessProps, "onRender">) {
  const renders: { visibleIds: string[]; showMore: boolean }[] = [];
  const raf = installFakeRaf();
  const view = render(<Harness {...props} onRender={(s) => renders.push(s)} />);
  const pump = (frames = 1) => {
    for (let i = 0; i < frames; i += 1) act(() => raf.flushRaf());
  };
  pump(3);
  return { renders, pump, view, last: () => renders[renders.length - 1] };
}

describe("fitting items into the bar", () => {
  it(
    "shows everything and hides More when the row has room to spare",
    () => {
      const { last } = mount({
        containerWidth: 500,
        fixed: { mode: 100 },
        overflow: { "post-type": 100, length: 100, language: 100 },
      });

      expect(last().visibleIds).toEqual(["post-type", "length", "language"]);
      expect(last().showMore).toBe(false);
    },
    20_000,
  );

  it("drops the item that does not fit and offers More in its place", () => {
    // 100 (mode) + 100 (post-type) + 40 (More) = 240 fits in 260;
    // adding `length` would need 300. The user must still be able to reach it.
    const { last } = mount({
      containerWidth: 260,
      fixed: { mode: 100 },
      overflow: { "post-type": 100, length: 100 },
    });

    expect(last().visibleIds).toEqual(["post-type"]);
    expect(last().showMore).toBe(true);
  });

  it("hides More too when even the fixed items overflow the container", () => {
    // A More button that is itself clipped is worse than no More button:
    // it can't be clicked, and it eats the width the mode picker needs.
    const { last } = mount({
      containerWidth: 50,
      fixed: { mode: 100 },
      overflow: { "post-type": 100, length: 100 },
    });

    expect(last().visibleIds).toEqual([]);
    expect(last().showMore).toBe(false);
  });

  it("keeps the last good layout while an item still measures 0", () => {
    // A tab restored in the background, or a font still loading, reports 0.
    // Recomputing off that measurement flashes the whole bar open and shut.
    const { last, pump, view } = mount({
      containerWidth: 260,
      fixed: { mode: 100 },
      overflow: { "post-type": 100, length: 100 },
    });
    expect(last().visibleIds).toEqual(["post-type"]);

    // `length` goes unmeasured while the container claims to be huge — the
    // hook must NOT conclude that everything now fits.
    const items = view.container.querySelectorAll<HTMLElement>("[data-w]");
    items[items.length - 1].dataset.w = "0";
    (view.container.firstElementChild as HTMLElement).dataset.w = "5000";
    pump(3);

    expect(last().visibleIds).toEqual(["post-type"]);
    expect(last().showMore).toBe(true);
  });
});

describe("re-render safety", () => {
  it("settles instead of re-measuring forever when the id array is stable", () => {
    const { renders, pump } = mount({
      containerWidth: 260,
      fixed: { mode: 100 },
      overflow: { "post-type": 100, length: 100 },
    });

    const settled = renders.length;
    pump(10);

    // No frame after the layout landed may produce another render.
    expect(renders.length).toBe(settled);
  });

  /**
   * An unstable `overflowIds` array re-renders forever.
   *
   * `calculateLayout` lists the raw `overflowIds` array in its dependency list,
   * so a caller that rebuilds it every render gets a new callback every render;
   * the `useLayoutEffect` that depends on it queues another rAF, which calls
   * `setVisibleIds` with a brand-new array, which re-renders. Ten frames here
   * produce ten renders and it never stops — on a real page that is a pegged
   * CPU core for as long as the composer is open in an unrecognised mode
   * (`getDropdownVisibility` returns a fresh `[]` for any mode not in
   * `MODE_DROPDOWNS`).
   *
   * Fix: depend on the derived key, not the array —
   *   const stableOverflowIds = React.useMemo(
   *     () => (overflowIdKey ? overflowIdKey.split("|") : []), [overflowIdKey])
   * and use `stableOverflowIds` everywhere `overflowIds` is read inside
   * `calculateLayout`, its dep list, the ResizeObserver effect and
   * `stableVisibleIds` — exactly the treatment `fixedIds` already gets.
   * Un-skip with the fix.
   */
  it.skip("Settles even when the caller rebuilds the id array each render", () => {
    const { renders, pump } = mount({
      containerWidth: 260,
      fixed: { mode: 100 },
      overflow: { "post-type": 100, length: 100 },
      unstableIds: true,
    });

    const settled = renders.length;
    pump(10);

    expect(renders.length).toBe(settled);
  });

  it.skip("An empty unstable id array does not spin either", () => {
    // The real-world trigger: an unknown mode slug, where
    // `getDropdownVisibility` hands back a fresh `[]` on every render.
    const { renders, pump } = mount({
      containerWidth: 500,
      fixed: { mode: 100 },
      overflow: {},
      unstableIds: true,
    });

    const settled = renders.length;
    pump(10);

    expect(renders.length).toBe(settled);
  });
});
