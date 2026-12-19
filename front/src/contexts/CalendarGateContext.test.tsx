/**
 * `CalendarGateContext` in every edition: nobody signed in or unverified ever makes it ask for usage, and
 * a gate read outside its provider fails loudly. What the cloud's plans lock: cloud/contexts/CalendarGateContext.test.tsx.
 */
import { act, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AuthContext } from "@/contexts/AuthContext";
import { CalendarGateProvider, useCalendarGate } from "@/contexts/CalendarGateContext";
import type { UserResponse } from "@/types/auth";
import { IntlWrapper } from "@/test/render";
import { makeUser } from "@/test/factories/user";
import { captureRequests } from "@/test/msw/record";
import { makeAuthValue } from "@/test/render/providers";

vi.mock("@/lib/billingTelemetry", async () =>
  (await import("@/test/fakes/telemetry")).billingTelemetryMock(),
);

const SLOW = 20_000;

function GateProbe() {
  const gate = useCalendarGate();
  return <span data-testid="locked">{String(gate.locked)}</span>;
}

function Harness({ user }: { user: UserResponse | null }) {
  return (
    <IntlWrapper>
      <AuthContext.Provider value={makeAuthValue({ user })}>
        <CalendarGateProvider>
          <GateProbe />
        </CalendarGateProvider>
      </AuthContext.Provider>
    </IntlWrapper>
  );
}

const lockedIs = async (value: boolean) => {
  await waitFor(() => expect(screen.getByTestId("locked")).toHaveTextContent(String(value)), { timeout: 10_000 });
  await act(async () => {});
};

describe("CalendarGateContext", () => {
  it("A signed-out visitor never triggers the probe (it is mounted app-wide, including marketing pages)", async () => {
    const requests = captureRequests();
    render(<Harness user={null} />);
    await lockedIs(false);
    expect(await requests.count("/api/usage/me")).toBe(0);
  }, SLOW);

  it("An unverified user never triggers the probe (the route answers 401 until the email is verified)", async () => {
    const requests = captureRequests();
    render(<Harness user={makeUser({ is_email_verified: false })} />);
    await lockedIs(false);
    expect(await requests.count("/api/usage/me")).toBe(0);
  }, SLOW);

  it("Using the gate outside its provider fails loudly instead of silently allowing writes", () => {
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
    expect(() => render(<GateProbe />)).toThrow("useCalendarGate must be used within a CalendarGateProvider");
    consoleError.mockRestore();
  });
});
