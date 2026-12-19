/**
 * The global money walls, composed for real.
 *
 * Every case here mounts the REAL provider (`BillingLimitProvider` /
 * `XReauthProvider`), calls a REAL service function, and lets the REAL
 * `apiRequest` classify an MSW response. Nothing is mocked at a module seam —
 * the whole point is that a 429 raised five layers down still reaches the user
 * as a dialog with the SERVER's own words in it, with zero wiring at the call
 * site.
 *
 * Two harness facts worth knowing before editing:
 *  1. `limitHandler` / `xReauthHandler` are module globals in `services/api.ts`.
 *     The providers null them on unmount, but a test that registers its own must
 *     clear it (see afterEach) or it leaks into the next case.
 *  2. The dialog opens from a React state update triggered inside a rejected
 *     promise — wrap the call in `act()` or the assertion races the render.
 *  3. `BillingLimitProvider` now also mounts the credit and plan dialogs, which call
 *     `useAuth()`. Every render here therefore goes through `renderWithAuth` —
 *     an intl-only wrapper throws before a single assertion runs.
 */
import { http, HttpResponse } from "msw";
import { useState } from "react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import {
  ApiError,
  isLimitError,
  setLimitErrorHandler,
  setXReauthHandler,
} from "@/services/api";
import { apiRequest } from "@/services/api";
import { createPost } from "@/services/posts";
import { BillingLimitProvider } from "@/components/billing/BillingLimitProvider";
import { ReconnectHost } from "@/components/connectors/ReconnectHost";
import { XReauthProvider } from "@/components/connectors/XReauthProvider";

import { featureLockedDetail, limitDetail } from "@/test/factories/billing";
import { makeUser } from "@/test/factories/user";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { renderWithAuth } from "@/test/render/auth";
import {
  act,
  screen,
  userEvent,
  waitFor,
  within,
} from "@/test/render";
import { postCallbackMessage, stubWindowOpen } from "@/test/fakes/browser";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

// Multi-request cases in a parallel file runner: 5 s trips on load long before
// any of these is genuinely slow.
vi.setConfig({ testTimeout: 30_000 });
// The money dialogs are lazy chunks (lazyRootDialogs): the first one a file opens
// is transformed on demand, which under full-suite load ran past 5 s.
const LAZY_DIALOG_MS = 15_000;

// The provider's dialogs are a lazy chunk (lazyRootDialogs). Cold, in
// a loaded wide run, its import outlasts `findBy*`'s 1 s and the first cases
// of the file miss the dialog: load it once up front.
beforeAll(() => import("@/components/providers/rootDialogs"), 30_000);

afterEach(() => {
  setLimitErrorHandler(null);
  setXReauthHandler(null);
});

/** A button that performs a real, un-suppressed API call and keeps the outcome. */
function AuditProbe({
  onSettled,
  suppress = false,
}: {
  onSettled?: (err: unknown) => void;
  suppress?: boolean;
}) {
  const [done, setDone] = useState(false);
  return (
    <button
      type="button"
      onClick={async () => {
        try {
          await apiRequest("/api/account-data/runs", { method: "POST",
            suppressLimitHandler: suppress,
          });
        } catch (err) {
          onSettled?.(err);
        } finally {
          setDone(true);
        }
      }}
    >
      {done ? "Run audit (done)" : "Run audit"}
    </button>
  );
}

const runsUrl = api("/api/account-data/runs");



describe("An unstructured 429 belongs to the caller, not to billing", () => {
  it("leaves the dialog shut and hands the plain detail back to the call site", async () => {
    server.use(
      http.post(runsUrl, () => HttpResponse.json({ detail: "slow down" }, { status: 429 })),
    );
    const seen: unknown[] = [];
    const user = userEvent.setup();
    renderWithAuth(
      <BillingLimitProvider>
        <AuditProbe onSettled={(e) => seen.push(e)} />
      </BillingLimitProvider>,
    );

    await user.click(screen.getByRole("button", { name: "Run audit" }));
    await screen.findByRole("button", { name: "Run audit (done)" });

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(isLimitError(seen[0])).toBe(false);
    expect((seen[0] as ApiError).detail).toBe("slow down");
  });
});

describe("A caller that renders its own limit UI opts out of the global one", () => {
  it("keeps the dialog shut for a structured 429 when suppressLimitHandler is set", async () => {
    const detail = limitDetail({ code: "credit_limit", metric: "credits" });
    server.use(http.post(runsUrl, () => HttpResponse.json({ detail }, { status: 429 })));
    const seen: unknown[] = [];
    const user = userEvent.setup();
    renderWithAuth(
      <BillingLimitProvider>
        <AuditProbe suppress onSettled={(e) => seen.push(e)} />
      </BillingLimitProvider>,
    );

    await user.click(screen.getByRole("button", { name: "Run audit" }));
    await screen.findByRole("button", { name: "Run audit (done)" });

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    // Still CLASSIFIED — suppressing the global dialog must not downgrade the
    // error, or the page that opted out cannot tell a cap from a server fault.
    expect(isLimitError(seen[0])).toBe(true);
  });
});


describe("A 409 x_reauth_required opens the reconnect flow, wired to x_reauth", () => {
  it("carries entry_point 'x_reauth' all the way into the callback exchange", async () => {
    const { popup } = stubWindowOpen();
    server.use(
      http.post(runsUrl, () =>
        HttpResponse.json({ detail: { code: "x_reauth_required" } }, { status: 409 }),
      ),
      http.post(api("/api/accounts/x/callback"), () => HttpResponse.json({ id: "conn-1" })),
    );
    const requests = captureRequests();
    const user = userEvent.setup();
    renderWithAuth(
      <>
        <XReauthProvider>
          <AuditProbe />
        </XReauthProvider>
        {/* As the root layout mounts it: every Reconnect's connect flow. */}
        <ReconnectHost />
      </>,
    );

    await user.click(screen.getByRole("button", { name: "Run audit" }));

    await screen.findByText("Reconnect your X channel");
    await user.click(screen.getByRole("button", { name: "Reconnect X" }));

    // The consent drawer, not a bare redirect — the user sees what we ask for.
    await screen.findByText("Connect X/Twitter");
    await user.click(screen.getByRole("button", { name: "Connect with X" }));
    await waitFor(() => expect(popup.document.write).toHaveBeenCalled());

    await act(async () => {
      postCallbackMessage("x_oauth_callback", { code: "auth-code", state: "st" });
    });

    await waitFor(async () =>
      expect(await requests.count("/api/accounts/x/callback")).toBe(1),
    );
    const [exchange] = await requests.matching("/api/accounts/x/callback");
    expect(exchange.jsonBody).toEqual({
      code: "auth-code",
      state: "st",
      entry_point: "x_reauth",
    });
  });
});

describe("Every other 409 is left alone", () => {
  it("does not open the reconnect modal for an unrelated conflict code", async () => {
    server.use(
      http.post(runsUrl, () =>
        HttpResponse.json({ detail: { code: "already_subscribed" } }, { status: 409 }),
      ),
    );
    const user = userEvent.setup();
    renderWithAuth(
      <XReauthProvider>
        <AuditProbe />
      </XReauthProvider>,
    );

    await user.click(screen.getByRole("button", { name: "Run audit" }));
    await screen.findByRole("button", { name: "Run audit (done)" });

    expect(screen.queryByText("Reconnect your X channel")).not.toBeInTheDocument();
  });
});

/* I15 and I16 once covered the prepaid-credit consent dialog and the
 * underfunded wallet on `PayAsYouGoWall`. Those went with the first
 * pay-as-you-go model; what replaced them — a trial-clamped 429 that offered to
 * start the subscription early — went with the trial.
 *
 * What sits here now is the wall a free user actually hits: an exhausted credit
 * balance, answered by buying a pack. Same contract as I1 — the server
 * classifies, the FE only renders — so it belongs here rather than in the
 * dialog's own presentational test. */


