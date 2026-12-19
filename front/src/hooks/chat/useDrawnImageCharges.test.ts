import { renderHook } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { CREDITS_SPENT_EVENT } from "@/services/usage";
import type { ActionCard } from "@/types/session";

import { useDrawnImageCharges } from "./useDrawnImageCharges";

const card = (status: string) => ({ kind: "image", generation: { id: status, status } }) as unknown as ActionCard;
const messages = (...statuses: string[]) => [{ cards: statuses.map(card) }];

describe("useDrawnImageCharges", () => {
  it("reads the balance anew each time an image card stops drawing, never while none does", () => {
    const spent = vi.fn();
    window.addEventListener(CREDITS_SPENT_EVENT, spent);
    const { rerender } = renderHook(({ m }) => useDrawnImageCharges(m), { initialProps: { m: messages("running", "running") } });
    expect(spent).not.toHaveBeenCalled();
    rerender({ m: messages("succeeded", "running") });
    expect(spent).toHaveBeenCalledTimes(1);
    rerender({ m: messages("succeeded", "running") });
    rerender({ m: messages("succeeded", "failed") });
    expect(spent).toHaveBeenCalledTimes(2);
    window.removeEventListener(CREDITS_SPENT_EVENT, spent);
  });
});
