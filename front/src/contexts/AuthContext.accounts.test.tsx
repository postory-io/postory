/**
 * §26 I11–I21 (+ the §4 "logout with a null user" edge case) — every path in
 * `AuthProvider` that WRITES `auth_token`.
 *
 * Each of those writes changes which tenant the whole app is looking at, so the
 * rule the suite pins is: a token write is always paired with a matching state
 * rebuild — a full page load for `switchAccount`/`logout`, and nothing at all
 * for the paths that must not navigate. A mismatch here is account-A data
 * rendered under account-B's session.
 *
 * Real provider, real `services/{auth,api,storedAccounts}`, real localStorage.
 * MSW answers HTTP; `window.location` is the only double.
 */
import { act, render, screen, waitFor } from "@testing-library/react";
import { useEffect } from "react";
import { http, HttpResponse } from "msw";
import analytics from "@/lib/analytics";
import { beforeEach, describe, expect, it } from "vitest";

import { AuthProvider, type AuthContextType } from "@/contexts/AuthContext";
import { useAuth } from "@/hooks/useAuth";
import { unsentKey } from "@/lib/unsentDraft";
import { STORED_ACCOUNTS_KEY, type StoredAccount } from "@/services/storedAccounts";
import type { UserResponse } from "@/types/auth";

import { makeStoredAccount, makeUser, seedStoredAccounts } from "@/test/factories/user";
import { stubLocation, type LocationStub } from "@/test/fakes/browser";
import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";

/**
 * Every case here mounts a real provider and waits on MSW. Vitest's default 5 s
 * budget is comfortable in isolation but not when the whole FE suite runs in
 * parallel inside the container, so each case gets explicit headroom.
 */
const SLOW = 20_000;
const slowIt = (name: string, fn: () => void | Promise<void>) => it(name, fn, SLOW);

/* ------------------------------------------------------------------ *
 * Harness
 * ------------------------------------------------------------------ */

let auth!: AuthContextType;

function Probe() {
  const value = useAuth();
  // Captured in an EFFECT, not during render: assigning a module variable
  // mid-render is an impurity. `act()` flushes effects, so `auth` always holds
  // the current context value by the time a test calls an action on it.
  useEffect(() => {
    auth = value;
  }, [value]);
  return (
    <div>
      <span data-testid="loading">{String(value.isLoading)}</span>
      <span data-testid="email">{value.user?.email ?? "-"}</span>
      <span data-testid="accounts">
        {value.storedAccounts.map((a) => a.email).join("|") || "-"}
      </span>
    </div>
  );
}

function mount() {
  return render(
    <AuthProvider>
      <Probe />
    </AuthProvider>,
  );
}

/**
 * `waitFor` resolves on a DOM assertion, but RTL DISABLES the act environment
 * for its duration and only drains a single `setTimeout(0)` afterwards — React's
 * passive effects are scheduled on its own scheduler and are not guaranteed to
 * have run. The `auth` handle above is written from such an effect, so reading
 * it straight after a `waitFor` can hand back the PREVIOUS commit's context
 * (i.e. `logout` still closed over `user === null`). Exiting an `act` scope
 * flushes passive effects synchronously, which makes the handoff deterministic.
 * Without this the file passes alone and fails under parallel load.
 */
const flushEffects = () => act(async () => {});

const settled = async () => {
  await waitFor(() => expect(screen.getByTestId("loading")).toHaveTextContent("false"), {
    timeout: 10_000,
  });
  await flushEffects();
};

function meByToken(map: Record<string, UserResponse>) {
  return http.get(api("/api/auth/me"), ({ request }) => {
    const token = request.headers.get("Authorization")?.replace(/^Bearer /, "") ?? "";
    const user = map[token];
    return user
      ? HttpResponse.json(user)
      : HttpResponse.json({ detail: "Not authenticated" }, { status: 401 });
  });
}

function storedNow(): StoredAccount[] {
  return JSON.parse(localStorage.getItem(STORED_ACCOUNTS_KEY) ?? "[]");
}

const userA = makeUser({ email: "a@test.postory" });
const userB = makeUser({ email: "b@test.postory" });

/** A signed-in-as-A browser that also remembers B. */
async function bootWithTwoAccounts() {
  seedStoredAccounts(
    [
      makeStoredAccount({ userId: userA.id, email: userA.email, token: "tokA" }),
      makeStoredAccount({ userId: userB.id, email: userB.email, token: "tokB" }),
    ],
    userA.id,
  );
  server.use(meByToken({ tokA: userA, tokB: userB }));
  mount();
  await settled();
  // Precondition, not decoration: every case below depends on the provider
  // having actually adopted A. If this ever regresses, the failure names the
  // boot rather than the cascade assertion 40 lines later.
  expect(screen.getByTestId("email")).toHaveTextContent("a@test.postory");
}

let location: LocationStub;

beforeEach(() => {
  location = stubLocation("http://localhost:3000/app");
  sessionStorage.clear();
});

/* ------------------------------------------------------------------ *
 * sign-in
 * ------------------------------------------------------------------ */

describe("AuthProvider sign-in", () => {
  slowIt("An email login stores the token, loads the user and reports the method to analytics", async () => {
    server.use(
      http.post(api("/api/auth/login"), () =>
        HttpResponse.json({ access_token: "tokA", token_type: "bearer" }),
      ),
      meByToken({ tokA: userA }),
    );
    mount();
    await settled();

    await act(async () => {
      await auth.login("a@test.postory", "pw");
    });

    expect(localStorage.getItem("auth_token")).toBe("tokA");
    expect(screen.getByTestId("email")).toHaveTextContent("a@test.postory");
    expect(storedNow()).toEqual([
      expect.objectContaining({ userId: userA.id, token: "tokA" }),
    ]);
    expect(analytics.capture).toHaveBeenCalledWith("user_logged_in", { method: "email" });
  });

  slowIt("A brand-new Google signup is NOT double-counted as a login", async () => {
    server.use(
      http.post(api("/api/auth/google"), () =>
        HttpResponse.json({ access_token: "tokA", token_type: "bearer", is_new_user: true }),
      ),
      meByToken({ tokA: userA }),
    );
    mount();
    await settled();

    await act(async () => {
      await auth.loginWithGoogle({ token: "google-id-token" });
    });

    expect(screen.getByTestId("email")).toHaveTextContent("a@test.postory");
    // The backend owns `user_registered`; firing `user_logged_in` too would
    // inflate the login funnel with every signup.
    expect(analytics.capture).not.toHaveBeenCalledWith("user_logged_in", expect.anything());
  });
});

/* ------------------------------------------------------------------ *
 * logout / remove / switch
 * ------------------------------------------------------------------ */

describe("AuthProvider logout cascade", () => {

  slowIt("a sign-out, or another account, takes this tab's unsent messages with it", async () => {
    const key = (user: UserResponse) => unsentKey(user.id, "home")!;
    sessionStorage.setItem(key(userA), "A's idea");
    sessionStorage.setItem(key(userB), "B's idea");
    await bootWithTwoAccounts();
    expect(sessionStorage.getItem(key(userA))).toBe("A's idea");
    expect(sessionStorage.getItem(key(userB))).toBeNull();

    act(() => auth.logout());
    expect(sessionStorage.getItem(key(userA))).toBeNull();
  });

  slowIt("switching accounts drops the unsent message of the one left", async () => {
    await bootWithTwoAccounts();
    sessionStorage.setItem(unsentKey(userA.id, "home")!, "A's idea");
    act(() => auth.switchAccount(userB.id));
    expect(sessionStorage.getItem(unsentKey(userA.id, "home")!)).toBeNull();
  });

  slowIt("Logging out of the last account clears the token AND forgets the browser", async () => {
    seedStoredAccounts(
      [makeStoredAccount({ userId: userA.id, email: userA.email, token: "tokA" })],
      userA.id,
    );
    server.use(meByToken({ tokA: userA }));
    mount();
    await settled();

    act(() => auth.logout());

    expect(localStorage.getItem("auth_token")).toBeNull();
    // Leaving the account list behind would show a "switch to" entry whose
    // token was just invalidated.
    expect(localStorage.getItem(STORED_ACCOUNTS_KEY)).toBeNull();
    expect(location.assign).not.toHaveBeenCalled();
  });

  slowIt("A last-account logout with a landing leaves for it, never via the /login guard", async () => {
    seedStoredAccounts(
      [makeStoredAccount({ userId: userA.id, email: userA.email, token: "tokA" })],
      userA.id,
    );
    server.use(meByToken({ tokA: userA }));
    mount();
    await settled();

    act(() => auth.logout({ signedOutTo: "/" }));

    expect(localStorage.getItem("auth_token")).toBeNull();
    expect(localStorage.getItem(STORED_ACCOUNTS_KEY)).toBeNull();
    expect(location.replace).toHaveBeenCalledWith("/");
    // The user stays in state until the page unloads: a signed-out render
    // would let AppShell's guard push /login?next=… first (the deleted
    // account's "Welcome back").
    expect(screen.getByTestId("email")).toHaveTextContent("a@test.postory");
  });

  slowIt("A landing does not stop the hand-off to another stored account", async () => {
    await bootWithTwoAccounts();

    act(() => auth.logout({ signedOutTo: "/" }));

    expect(localStorage.getItem("auth_token")).toBe("tokB");
    expect(location.assign).toHaveBeenCalledWith("/app");
    expect(location.replace).not.toHaveBeenCalled();
    expect(sessionStorage.getItem("postory.account_deleted")).toBeNull();
  });

  slowIt("A deleted account's last logout lands on / with the flag that shows 'Account deleted.'", async () => {
    seedStoredAccounts(
      [makeStoredAccount({ userId: userA.id, email: userA.email, token: "tokA" })],
      userA.id,
    );
    server.use(meByToken({ tokA: userA }));
    mount();
    await settled();

    act(() => auth.logout({ signedOutTo: "/", accountDeleted: true }));

    expect(localStorage.getItem("auth_token")).toBeNull();
    expect(location.replace).toHaveBeenCalledWith("/?deleted=1");
    expect(sessionStorage.getItem("postory.account_deleted")).toBe("1");
  });

  slowIt("A deleted account handed off to another stored one carries the flag to /app", async () => {
    await bootWithTwoAccounts();

    act(() => auth.logout({ signedOutTo: "/", accountDeleted: true }));

    expect(localStorage.getItem("auth_token")).toBe("tokB");
    expect(storedNow().map((a) => a.email)).toEqual(["b@test.postory"]);
    expect(location.assign).toHaveBeenCalledWith("/app?deleted=1");
    expect(sessionStorage.getItem("postory.account_deleted")).toBe("1");
  });

  slowIt("Removing the account you are signed into takes the same cascade as logout", async () => {
    await bootWithTwoAccounts();

    act(() => auth.removeAccount(userA.id));

    expect(storedNow().map((a) => a.email)).toEqual(["b@test.postory"]);
    expect(localStorage.getItem("auth_token")).toBe("tokB");
    expect(location.assign).toHaveBeenCalledWith("/app");
  });

  slowIt("Removing the OTHER account leaves the current session completely untouched", async () => {
    await bootWithTwoAccounts();

    act(() => auth.removeAccount(userB.id));

    expect(storedNow().map((a) => a.email)).toEqual(["a@test.postory"]);
    expect(screen.getByTestId("accounts")).toHaveTextContent("a@test.postory");
    expect(localStorage.getItem("auth_token")).toBe("tokA");
    // No navigation: nothing about the active identity changed.
    expect(location.assign).not.toHaveBeenCalled();
  });

  slowIt("Switching to an id that is not stored is a no-op, not a token wipe", async () => {
    await bootWithTwoAccounts();

    act(() => auth.switchAccount("00000000-0000-4000-8000-000000000000"));

    expect(localStorage.getItem("auth_token")).toBe("tokA");
    expect(location.assign).not.toHaveBeenCalled();
  });

  slowIt("switches to a stored account by writing its token and reloading", async () => {
    await bootWithTwoAccounts();

    act(() => auth.switchAccount(userB.id));

    expect(localStorage.getItem("auth_token")).toBe("tokB");
    expect(location.assign).toHaveBeenCalledWith("/app");
  });

  /** A banned A (no `user` loaded: /me answers status banned), optionally also remembering B. */
  async function bootBanned(alsoB: boolean) {
    seedStoredAccounts(
      [
        makeStoredAccount({ userId: userA.id, email: userA.email, token: "tokA" }),
        ...(alsoB ? [makeStoredAccount({ userId: userB.id, email: userB.email, token: "tokB" })] : []),
      ],
      userA.id,
    );
    server.use(
      http.get(api("/api/auth/me"), () =>
        HttpResponse.json(makeUser({ id: userA.id, status: "banned", status_reason: "spam" })),
      ),
    );
    mount();
    await settled();
    expect(screen.getByTestId("email")).toHaveTextContent("-");
  }

  slowIt("Logging out of a banned account (no `user`) signs it out, not back into itself", async () => {
    // Reachable from the banned screen and from an exhausted retry ladder. With
    // `user` null the account holding the active token used to stay stored,
    // become `remaining[0]` and be re-activated: /app reloaded onto the banned
    // screen.
    await bootBanned(false);

    act(() => auth.logout());

    expect(localStorage.getItem("auth_token")).toBeNull();
    expect(localStorage.getItem(STORED_ACCOUNTS_KEY)).toBeNull();
    expect(location.assign).not.toHaveBeenCalled();
  });

  slowIt("§4b: logging out of a banned account hands off to the OTHER stored account", async () => {
    await bootBanned(true);

    act(() => auth.logout());

    expect(storedNow().map((a) => a.email)).toEqual(["b@test.postory"]);
    expect(localStorage.getItem("auth_token")).toBe("tokB");
    expect(location.assign).toHaveBeenCalledWith("/app");
  });
});

/* ------------------------------------------------------------------ *
 * cross-tab
 * ------------------------------------------------------------------ */

describe("AuthProvider cross-tab sync", () => {
  function fireStorage(key: string, oldValue: string | null, newValue: string | null) {
    act(() => {
      window.dispatchEvent(new StorageEvent("storage", { key, oldValue, newValue }));
    });
  }

  slowIt("Another tab swapping the active token to another account forces a reload — the tenant-isolation backstop", async () => {
    await bootWithTwoAccounts();

    localStorage.setItem("auth_token", "tokB");
    fireStorage("auth_token", "tokA", "tokB");

    await waitFor(() => expect(location.reload).toHaveBeenCalledTimes(1));
  });

  slowIt("A new token for an account this browser does not remember yet is judged by /me's id, and another id reloads", async () => {
    await bootWithTwoAccounts();
    const userC = makeUser({ email: "c@test.postory" });
    server.use(meByToken({ tokA: userA, tokB: userB, tokC: userC }));

    localStorage.setItem("auth_token", "tokC");
    fireStorage("auth_token", "tokA", "tokC");

    await waitFor(() => expect(location.reload).toHaveBeenCalledTimes(1));
    expect(screen.getByTestId("email")).toHaveTextContent("a@test.postory");
  });

  slowIt("A new token for the SAME account (email verified in another tab) refreshes the user in place, no reload", async () => {
    const unverified = makeUser({ email: "new@test.postory", is_email_verified: false });
    const verified = { ...unverified, is_email_verified: true };
    seedStoredAccounts(
      [makeStoredAccount({ userId: unverified.id, email: unverified.email, token: "tokOld" })],
      unverified.id,
    );
    server.use(meByToken({ tokOld: unverified, tokNew: verified }));
    mount();
    await settled();
    expect(auth.user?.is_email_verified).toBe(false);

    localStorage.setItem("auth_token", "tokNew");
    fireStorage("auth_token", "tokOld", "tokNew");

    await waitFor(() => expect(auth.user?.is_email_verified).toBe(true));
    await flushEffects();
    expect(location.reload).not.toHaveBeenCalled();
    expect(location.assign).not.toHaveBeenCalled();
    expect(location.replace).not.toHaveBeenCalled();
    expect(storedNow().find((a) => a.userId === unverified.id)?.token).toBe("tokNew");
  });

  slowIt("A removed token (logout in another tab) reloads", async () => {
    await bootWithTwoAccounts();

    localStorage.removeItem("auth_token");
    fireStorage("auth_token", "tokA", null);

    expect(location.reload).toHaveBeenCalledTimes(1);
  });

  slowIt("A new token /me refuses reloads rather than keep showing the old identity", async () => {
    await bootWithTwoAccounts();

    localStorage.setItem("auth_token", "tokDead");
    fireStorage("auth_token", "tokA", "tokDead");

    await waitFor(() => expect(location.reload).toHaveBeenCalledTimes(1));
  });

  slowIt("A storage event whose value did not change must not reload (two tabs would ping-pong forever)", async () => {
    await bootWithTwoAccounts();

    fireStorage("auth_token", "tokA", "tokA");

    expect(location.reload).not.toHaveBeenCalled();
  });

  slowIt("Another tab editing the account list refreshes the switcher without reloading", async () => {
    await bootWithTwoAccounts();

    localStorage.setItem(
      STORED_ACCOUNTS_KEY,
      JSON.stringify([makeStoredAccount({ userId: userA.id, email: userA.email, token: "tokA" })]),
    );
    fireStorage(STORED_ACCOUNTS_KEY, null, "[]");

    await waitFor(() =>
      expect(screen.getByTestId("accounts")).toHaveTextContent("a@test.postory"),
    );
    expect(screen.getByTestId("accounts")).not.toHaveTextContent("b@test.postory");
    expect(location.reload).not.toHaveBeenCalled();
  });
});

/* ------------------------------------------------------------------ *
 * upsert
 * ------------------------------------------------------------------ */

describe("AuthProvider stored-account upsert", () => {
  slowIt("re-authenticating an existing account keeps its original addedAt, so the switcher order is stable", async () => {
    seedStoredAccounts(
      [
        makeStoredAccount({
          userId: userA.id,
          email: userA.email,
          token: "tokA",
          addedAt: 1,
        }),
      ],
      userA.id,
    );
    server.use(meByToken({ tokA: userA }));

    mount();
    await settled();

    expect(storedNow()).toEqual([expect.objectContaining({ userId: userA.id, addedAt: 1 })]);
  });
});
