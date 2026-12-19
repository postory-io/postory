/**
 * The one check before every "Publish now" confirm: an account
 * that needs a reconnect says so — the composer's answer — and no confirm opens.
 */
import { renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { HeldConnectionsProvider } from "@/components/calendar/heldConnections";
import { IntlWrapper } from "@/test/render";

const { toastError, notifyXReauth } = vi.hoisted(() => ({ toastError: vi.fn(), notifyXReauth: vi.fn() }));
vi.mock("sonner", () => ({ toast: { error: toastError } }));
vi.mock("@/services/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/api")>()),
  notifyXReauth,
}));

import { usePublishNowCheck } from "./publishNowGuard";

const roster = [
  { id: "ok", token_status: "valid" as const },
  { id: "expired", token_status: "expired" as const },
  { id: "legacy-x", platform: "x", requires_reauth: true },
];

function Wrapper({ children }: { children: ReactNode }) {
  return (
    <IntlWrapper>
      <HeldConnectionsProvider connectors={roster}>{children}</HeldConnectionsProvider>
    </IntlWrapper>
  );
}

const check = () => renderHook(() => usePublishNowCheck(), { wrapper: Wrapper }).result.current;

describe("usePublishNowCheck", () => {
  beforeEach(() => {
    toastError.mockClear();
    notifyXReauth.mockClear();
  });

  it("lets a healthy account (or one the roster does not hold) through to the confirm", () => {
    expect(check()("ok")).toBe(true);
    expect(check()("not-on-roster")).toBe(true);
    expect(check()({ id: "card", token_status: "valid" })).toBe(true);
    expect(toastError).not.toHaveBeenCalled();
  });

  it("says Reconnect for an account whose token is not good, instead of the confirm", () => {
    expect(check()("expired")).toBe(false);
    expect(toastError).toHaveBeenCalledWith(
      "Reconnect this channel before publishing.",
      expect.objectContaining({ action: expect.objectContaining({ label: "Reconnect now" }) }),
    );
    expect(notifyXReauth).not.toHaveBeenCalled();
  });

  it("opens the reconnect-to-X modal for a legacy X account", () => {
    expect(check()("legacy-x")).toBe(false);
    expect(notifyXReauth).toHaveBeenCalledTimes(1);
    expect(toastError).not.toHaveBeenCalled();
  });

  it("checks every account of a publish to several", () => {
    expect(check()(["ok", "expired"])).toBe(false);
  });
});
