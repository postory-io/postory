/**
 * `/login?addAccount=1`, end to end.
 *
 * Every user may keep up to MAX_ACCOUNTS accounts in a browser.
 *
 * The cap that guards the flow is enforced AFTER authentication (the backend has
 * no idea how many sessions this browser holds), so the only safe design is
 * snapshot -> log in -> roll everything back. That rollback has to restore three
 * separate things — the stored-account list, the active `auth_token`, and
 * `AuthContext.user` — and if any one of them is missed the browser is left
 * signed in as an account that was just rejected.
 *
 * Real `AuthProvider`, real `services/storedAccounts` over jsdom localStorage,
 * MSW on the wire.
 */
import { act, render, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { useEffect } from "react";
import { beforeEach, describe, expect, it } from "vitest";

import { AuthProvider, type AuthContextType } from "@/contexts/AuthContext";
import {
  AddAccountCapError,
  useAddAccountMode,
  type AddAccountSnapshot,
} from "@/hooks/useAddAccountMode";
import { useAuth } from "@/hooks/useAuth";
import { MAX_ACCOUNTS, STORED_ACCOUNTS_KEY, type StoredAccount } from "@/services/storedAccounts";
import type { UserResponse } from "@/types/auth";

import { makeStoredAccount, makeUser, seedStoredAccounts } from "@/test/factories/user";
import { stubLocation } from "@/test/fakes/browser";
import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { setSearchParams } from "@/test/setup";

let auth!: AuthContextType;
let addAccount!: ReturnType<typeof useAddAccountMode>;

function Probe() {
  const value = useAuth();
  const mode = useAddAccountMode();
  // Captured in an EFFECT: assigning a module variable during render is an
  // impurity. `act()` flushes effects, so both handles are current whenever a
  // test uses them.
  useEffect(() => {
    auth = value;
    addAccount = mode;
  }, [value, mode]);
  return (
    <div>
      <span data-testid="loading">{String(value.isLoading)}</span>
      <span data-testid="email">{value.user?.email ?? "-"}</span>
    </div>
  );
}

const userA = makeUser({ email: "a@test.postory" });
const userB = makeUser({ email: "b@test.postory" });
const userC = makeUser({ email: "c@test.postory" });
/** Same account as A, but flagged admin by the backend. */
const adminA = makeUser({ id: userA.id, email: userA.email, is_admin: true });

/** The container is slow enough that a full auth round-trip needs headroom. */
const SLOW = 20_000;

function storedNow(): StoredAccount[] {
  return JSON.parse(localStorage.getItem(STORED_ACCOUNTS_KEY) ?? "[]");
}

function wireAuth(map: Record<string, UserResponse>, newToken: string) {
  server.use(
    http.post(api("/api/auth/login"), () =>
      HttpResponse.json({ access_token: newToken, token_type: "bearer" }),
    ),
    http.get(api("/api/auth/me"), ({ request }) => {
      const token = request.headers.get("Authorization")?.replace(/^Bearer /, "") ?? "";
      const user = map[token];
      return user
        ? HttpResponse.json(user)
        : HttpResponse.json({ detail: "Not authenticated" }, { status: 401 });
    }),
  );
}

async function boot(accounts: StoredAccount[]) {
  seedStoredAccounts(accounts, userA.id);
  render(
    <AuthProvider>
      <Probe />
    </AuthProvider>,
  );
  await waitFor(() => expect(screen.getByTestId("loading")).toHaveTextContent("false"), {
    timeout: 10_000,
  });
  // `waitFor` resolves on the DOM; RTL disables the act environment while it
  // runs, so the passive effect that publishes `auth`/`addAccount` may not have
  // fired yet. Exiting an act scope flushes it — otherwise `addAccount.snapshot`
  // can still be the pre-boot closure under parallel load.
  await act(async () => {});
  expect(screen.getByTestId("email")).toHaveTextContent("a@test.postory");
}

/**
 * Log in as C (or `email`), then finalize. Returns what `finalize` threw plus
 * the snapshot it ran against.
 */
async function loginThenFinalize(
  opts: { email?: string } = {},
): Promise<{ error: unknown; snap: AddAccountSnapshot }> {
  const snap = addAccount.snapshot();
  await act(async () => {
    await auth.login(opts.email ?? "c@test.postory", "pw");
  });
  let error: unknown;
  await act(async () => {
    try {
      await addAccount.finalize(snap);
    } catch (e) {
      error = e;
    }
  });
  return { error, snap };
}

const twoAccounts = () => [
  makeStoredAccount({ userId: userA.id, email: userA.email, token: "tokA" }),
  makeStoredAccount({ userId: userB.id, email: userB.email, token: "tokB" }),
];

/** As many accounts as a browser keeps, A signed in and B among them. */
const fullBrowser = () => [
  ...twoAccounts(),
  ...Array.from({ length: MAX_ACCOUNTS - 2 }, () => makeStoredAccount()),
];

beforeEach(() => {
  stubLocation("http://localhost:3000/login?addAccount=1");
  wireAuth({ tokA: userA, tokB: userB, tokC: userC }, "tokC");
});

describe("add-account cap", () => {
  it("A regular user adds another account and keeps the ones they had", async () => {
    setSearchParams({ addAccount: "1" });
    await boot(twoAccounts());

    const { error } = await loginThenFinalize();

    expect(error).toBeUndefined();
    expect(localStorage.getItem("auth_token")).toBe("tokC");
    expect(storedNow().map((a) => a.email)).toEqual([userA.email, userB.email, userC.email]);
  }, SLOW);

  it("An eleventh account is rejected and the browser is left EXACTLY as it was", async () => {
    setSearchParams({ addAccount: "1" });
    await boot(fullBrowser());

    const { error, snap } = await loginThenFinalize();

    expect(error).toBeInstanceOf(AddAccountCapError);
    // All three pieces of session state must be back: list, token, user.
    expect(storedNow()).toEqual(snap.previousAccounts);
    expect(localStorage.getItem("auth_token")).toBe("tokA");
    await waitFor(
      () => expect(screen.getByTestId("email")).toHaveTextContent("a@test.postory"),
      { timeout: 10_000 },
    );
  }, SLOW);

  it("The same login OUTSIDE add-account mode is not capped — the guard is scoped, not global", async () => {
    // Without ?addAccount=1 this is an ordinary sign-in (the previous session is
    // simply replaced), so blocking it would break normal login on a browser
    // that already remembers its ten accounts.
    setSearchParams({});
    await boot(fullBrowser());

    const { error } = await loginThenFinalize();

    expect(error).toBeUndefined();
    expect(localStorage.getItem("auth_token")).toBe("tokC");
    expect(storedNow().map((a) => a.email)).toContain("c@test.postory");
  }, SLOW);

  it("re-logging into an account this browser already holds is never capped", async () => {
    setSearchParams({ addAccount: "1" });
    await boot(fullBrowser());
    // The "new" login resolves to B, which is already stored.
    server.use(
      http.post(api("/api/auth/login"), () =>
        HttpResponse.json({ access_token: "tokB", token_type: "bearer" }),
      ),
    );

    const { error } = await loginThenFinalize({ email: "b@test.postory" });

    expect(error).toBeUndefined();
    expect(localStorage.getItem("auth_token")).toBe("tokB");
    expect(storedNow()).toHaveLength(MAX_ACCOUNTS);
  }, SLOW);

});
