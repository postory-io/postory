/**
 * `sonner` mock factory.
 *
 * `toast` is BOTH callable and namespaced — `OnboardingPopover` uses
 * `toast("…")` while everything else uses `toast.error(...)`. A plain object
 * mock breaks the former with "toast is not a function", so the mock must be a
 * function with the namespace attached.
 *
 * Toast copy is a real user-facing contract in the composer (18 distinct
 * blocking messages), so tests SHOULD assert on it.
 *
 * Usage — `vi.mock` is hoisted, so the factory must not close over an import:
 *
 *   vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());
 *   // then, in the test:
 *   const { toast } = await import("sonner");
 *   expect(toast.error).toHaveBeenCalledWith("Video is too large");
 */
import { vi, type Mock } from "vitest";

export interface ToastSpy extends Mock {
  success: Mock;
  error: Mock;
  warning: Mock;
  info: Mock;
  message: Mock;
  loading: Mock;
  dismiss: Mock;
  custom: Mock;
  promise: Mock;
}

export function makeToastSpy(): ToastSpy {
  const base = vi.fn() as ToastSpy;
  base.success = vi.fn();
  base.error = vi.fn();
  base.warning = vi.fn();
  base.info = vi.fn();
  base.message = vi.fn();
  base.loading = vi.fn();
  base.dismiss = vi.fn();
  base.custom = vi.fn();
  base.promise = vi.fn();
  return base;
}

/** The module shape to hand `vi.mock("sonner", …)`. */
export function sonnerMock() {
  const toast = makeToastSpy();
  return { toast, Toaster: () => null };
}

/** §29 spells it `toastSpy()`. Alias for readability at the call site. */
export const toastSpy = makeToastSpy;

/**
 * Invoke the `action.onClick` a toast was created with — an undo affordance is
 * ONLY reachable through it, so an undo test cannot exist without this.
 */
export function fireToastAction(spy: Mock, callIndex = -1): void {
  const calls = spy.mock.calls;
  const call = calls.at(callIndex);
  if (!call) throw new Error("fireToastAction: the toast spy was never called");
  const options = call[1] as { action?: { onClick?: (e?: unknown) => void } } | undefined;
  if (!options?.action?.onClick) {
    throw new Error("fireToastAction: that toast carried no `action.onClick`");
  }
  options.action.onClick();
}
