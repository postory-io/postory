import { afterEach, expect, it, vi } from "vitest";
import { signInForMcp } from "./mcpLogin";
import { clearAuthToken, markFullPageNavigation } from "@/services/api";

vi.mock("@/services/api", () => ({ clearAuthToken: vi.fn(), markFullPageNavigation: vi.fn() }));

const location = window.location;
afterEach(() => Object.defineProperty(window, "location", { configurable: true, value: location }));

it("preserves exact consent transaction and stored sessions while replacing only the active login", () => {
  const replace = vi.fn();
  Object.defineProperty(window, "location", { configurable: true, value: { replace } });
  localStorage.setItem("stored-session-sentinel", "keep");
  signInForMcp("transaction+with/special?characters");
  expect(clearAuthToken).toHaveBeenCalledOnce();
  expect(markFullPageNavigation).toHaveBeenCalledOnce();
  const login = new URL(replace.mock.calls[0][0], "https://postory.test");
  const consent = new URL(login.searchParams.get("next")!, login.origin);
  expect(login.pathname).toBe("/login");
  expect(consent.pathname).toBe("/ai-apps/connect");
  expect(consent.searchParams.get("txn")).toBe("transaction+with/special?characters");
  expect(localStorage.getItem("stored-session-sentinel")).toBe("keep");
});
