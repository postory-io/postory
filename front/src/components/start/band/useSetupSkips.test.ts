/**
 * `start_setup_done` has one writer: Home's band and the header panel both
 * run `useRecordSetupDone`, and a finished setup is written once; after a
 * finishing skip the write waits out the toast's Undo, and an Undo cancels it.
 */
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  user: { id: "u1", onboarding_checklist: {} as Record<string, unknown> },
  refresh: vi.fn(async () => {}),
  flag: vi.fn(async () => ({ message: "OK" })),
  skip: vi.fn(async () => ({})),
}));
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => ({ user: mocks.user, refreshUser: mocks.refresh }) }));
vi.mock("@/services/onboarding", () => ({
  setOnboardingFlag: mocks.flag,
  skipOnboardingStep: mocks.skip,
  unskipOnboardingStep: mocks.skip,
}));
vi.mock("react-intl", () => ({ useIntl: () => ({ formatMessage: (d: { defaultMessage: string }) => d.defaultMessage }) }));
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

import { UNDO_MS, useRecordSetupDone, useSetupSkips } from "./useSetupSkips";

beforeEach(() => {
  vi.useFakeTimers();
  mocks.flag.mockClear();
});
afterEach(() => vi.useRealTimers());

describe("useRecordSetupDone", () => {
  it("writes the finished flag once, whichever surfaces watch", async () => {
    mocks.user = { id: "u-both", onboarding_checklist: {} };
    renderHook(() => useRecordSetupDone({ enabled: true, finished: true }));
    renderHook(() => useRecordSetupDone({ enabled: true, finished: true }));
    await act(async () => {
      await vi.runAllTimersAsync();
    });
    expect(mocks.flag).toHaveBeenCalledTimes(1);
    expect(mocks.flag).toHaveBeenCalledWith("start_setup_done");
  });

  it("after a finishing skip waits out the Undo; an Undo cancels the write", async () => {
    mocks.user = { id: "u-undo", onboarding_checklist: {} };
    const skips = renderHook(() => useSetupSkips());
    act(() => skips.result.current.skip("voice", { finishes: true }));
    const band = renderHook(({ finished }) => useRecordSetupDone({ enabled: true, finished }), {
      initialProps: { finished: true },
    });
    const panel = renderHook(({ finished }) => useRecordSetupDone({ enabled: true, finished }), {
      initialProps: { finished: true },
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(UNDO_MS - 1000);
    });
    expect(mocks.flag).not.toHaveBeenCalled();
    // Undo: setup is open again on both surfaces.
    band.rerender({ finished: false });
    panel.rerender({ finished: false });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(UNDO_MS);
    });
    expect(mocks.flag).not.toHaveBeenCalled();
  });
});
