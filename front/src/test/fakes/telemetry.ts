/**
 * Product analytics + billing-telemetry doubles.
 *
 * `setup.ts` already mocks the analytics library globally so nothing phones home. These
 * are for tests whose SUBJECT is the analytics call — notably the billing
 * failure paths, where the exact `failure_kind` string is what the product analytics
 * dashboards group on, so it is a contract worth asserting.
 */
import { vi, type Mock } from "vitest";

export interface AnalyticsRecorder {
  init: Mock;
  capture: Mock;
  captureException: Mock;
  identify: Mock;
  reset: Mock;
  opt_in_capturing: Mock;
  opt_out_capturing: Mock;
  has_opted_out_capturing: Mock;
  startSessionRecording: Mock;
  stopSessionRecording: Mock;
  /** Every call in ORDER across all methods — U117 needs ordering, not counts. */
  calls: { method: string; args: unknown[] }[];
  __loaded: boolean;
}

export function recordingAnalytics(): AnalyticsRecorder {
  const calls: { method: string; args: unknown[] }[] = [];
  const track = (method: string) =>
    vi.fn((...args: unknown[]) => {
      calls.push({ method, args });
    });
  return {
    init: track("init"),
    capture: track("capture"),
    captureException: track("captureException"),
    identify: track("identify"),
    reset: track("reset"),
    opt_in_capturing: track("opt_in_capturing"),
    opt_out_capturing: track("opt_out_capturing"),
    // identifyWhenReady asks before every identify(): not a recorded step.
    has_opted_out_capturing: vi.fn(() => false),
    // The admin replay policy calls these right after identify(); omitting them
    // makes every admin sign-in throw inside handleUserData.
    startSessionRecording: track("startSessionRecording"),
    stopSessionRecording: track("stopSessionRecording"),
    calls,
    __loaded: true,
  };
}

/** The module shape for `vi.mock("@/lib/analytics", …)`. */
export function analyticsMock() {
  const recorder = recordingAnalytics();
  return { default: recorder, ...recorder };
}

/**
 * The module shape for `vi.mock("@/lib/billingTelemetry", …)`.
 * ~12 billing cases assert on the `failure_kind` passed here.
 */
export function billingTelemetryMock() {
  return {
    captureBillingError: vi.fn(),
    billingErrorMessage: vi.fn((err: unknown) =>
      err instanceof Error ? err.message : "Something went wrong",
    ),
  };
}

/** §32 spells it `spyBillingTelemetry()`. */
export const spyBillingTelemetry = billingTelemetryMock;
