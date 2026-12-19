/**
 * The self-delete landing (`/?deleted=1`, `/app?deleted=1` — AuthContext.logout
 * with `accountDeleted`) shows the "Account deleted." toast once and leaves a
 * clean URL.
 * The flag counts only beside logout's one-time sessionStorage marker: a
 * crafted `?deleted=1` link is stripped with no toast.
 */
import { render, waitFor } from "@testing-library/react";
import { StrictMode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

import { toast } from "sonner";
import { IntlProvider } from "@/components/IntlProvider";
import { AccountDeletedNotice } from "@/components/providers/AccountDeletedNotice";
import { markAccountDeleted, takeAccountDeletedMarker } from "@/lib/accountDeletedFlag";

function mount() {
  return render(
    <StrictMode>
      <IntlProvider>
        <AccountDeletedNotice />
      </IntlProvider>
    </StrictMode>,
  );
}

beforeEach(() => {
  sessionStorage.clear();
  window.history.replaceState(null, "", "/");
});

describe("AccountDeletedNotice", () => {
  it("shows the toast once and strips only its flag", async () => {
    window.history.replaceState(null, "", "/app?deleted=1&tab=x#top");
    markAccountDeleted();
    mount();

    await waitFor(() => expect(toast.success).toHaveBeenCalledTimes(1));
    expect(toast.success).toHaveBeenCalledWith("Account deleted.", { id: "account-deleted" });
    expect(`${window.location.pathname}${window.location.search}${window.location.hash}`).toBe("/app?tab=x#top");
  });

  it("shows nothing without the flag", async () => {
    window.history.replaceState(null, "", "/?other=1");
    mount();

    await new Promise((r) => setTimeout(r, 50));
    expect(toast.success).not.toHaveBeenCalled();
    expect(window.location.search).toBe("?other=1");
  });

  it("a crafted link (flag, no marker) shows nothing and loses its flag", async () => {
    window.history.replaceState(null, "", "/app?deleted=1&tab=x");
    mount();

    await new Promise((r) => setTimeout(r, 50));
    expect(toast.success).not.toHaveBeenCalled();
    expect(`${window.location.pathname}${window.location.search}`).toBe("/app?tab=x");
  });

  it("a marker without the flag shows nothing and is cleared", async () => {
    window.history.replaceState(null, "", "/app");
    markAccountDeleted();
    mount();

    await new Promise((r) => setTimeout(r, 50));
    expect(toast.success).not.toHaveBeenCalled();
    expect(takeAccountDeletedMarker()).toBe(false);
  });
});
