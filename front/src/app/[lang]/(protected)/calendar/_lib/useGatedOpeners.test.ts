/**
 * The connect-a-channel gate on the calendar's New post:
 * only a user known to have no channel is told to connect one.
 */
import { act, renderHook } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import type { CalendarPostComposerState } from "./useCalendarPostComposer";
import { useGatedOpeners } from "./useGatedOpeners";

const press = (over: { hasConnectors?: boolean; connectorsLoading?: boolean; connectorsError?: boolean }) => {
  const openComposePost = vi.fn();
  const refreshConnectors = vi.fn(async () => null);
  const { result } = renderHook(() => useGatedOpeners({
    blockDraft: () => false,
    draftsOnly: false,
    hasConnectors: false,
    connectorsLoading: false,
    connectorsError: false,
    refreshConnectors,
    composer: { openComposePost } as unknown as CalendarPostComposerState,
    ...over,
  }));
  act(() => result.current.gatedComposePost("2027-01-15", "09:00"));
  return { opened: openComposePost.mock.calls.length, asked: result.current.connectModalOpen, reads: refreshConnectors.mock.calls.length };
};

it("opens the composer and reads the accounts again when their read failed", () => {
  expect(press({ connectorsError: true })).toEqual({ opened: 1, asked: false, reads: 1 });
});

it("asks a user with no channel to connect one", () => {
  expect(press({})).toEqual({ opened: 0, asked: true, reads: 0 });
});

it("opens the composer for one who has channels, a later failed read included", () => {
  expect(press({ hasConnectors: true })).toEqual({ opened: 1, asked: false, reads: 0 });
  expect(press({ hasConnectors: true, connectorsError: true })).toEqual({ opened: 1, asked: false, reads: 0 });
});

it("opens it over the first load too, with no second read", () => {
  expect(press({ connectorsLoading: true })).toEqual({ opened: 1, asked: false, reads: 0 });
});
