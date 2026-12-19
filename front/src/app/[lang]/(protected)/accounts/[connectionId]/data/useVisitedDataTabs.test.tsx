import { expect, it } from "vitest";

import { act, renderHook } from "@/test/render";

import { useVisitedDataTabs } from "./useVisitedDataTabs";

it("loads the linked tab first and remembers tabs opened from the bar", () => {
  const { result, rerender } = renderHook(
    ({ requestedTab }: { requestedTab: string | null }) =>
      useVisitedDataTabs(requestedTab),
    { initialProps: { requestedTab: "received_replies" as string | null } },
  );
  expect(result.current.tab).toBe("received_replies");
  expect([...result.current.visitedTabs]).toEqual(["received_replies"]);

  act(() => result.current.visitTab("posts"));
  expect(result.current.tab).toBe("posts");
  rerender({ requestedTab: "activity" });
  expect(result.current.tab).toBe("activity");
  expect([...result.current.visitedTabs]).toEqual(["received_replies", "posts", "activity"]);
});

it("starts on posts for an invalid deep link", () => {
  const { result } = renderHook(() => useVisitedDataTabs("unknown"));
  expect(result.current.tab).toBe("posts");
  // An old `?tab=followers` link (the follow graph left with account health),
  // or `?tab=replies` (the own-replies list left with the import).
  const { result: old } = renderHook(() => useVisitedDataTabs("followers"));
  expect(old.current.tab).toBe("posts");
  const { result: replies } = renderHook(() => useVisitedDataTabs("replies"));
  expect(replies.current.tab).toBe("posts");
  expect([...result.current.visitedTabs]).toEqual(["posts"]);
});
