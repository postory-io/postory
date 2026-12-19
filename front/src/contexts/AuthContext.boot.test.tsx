/**
 * `AuthProvider`'s mount-time token state machine.
 *
 * Integration in the §3.2 sense: the REAL provider, the REAL `services/auth` +
 * `services/api` fetch wrapper, the REAL `services/storedAccounts` over jsdom's
 * real `localStorage`. Only MSW answers HTTP and only `window.location` is
 * doubled (jsdom cannot navigate).
 *
 * The three mount branches are the whole risk surface: no token, 401 (an
 * in-memory cascade across stored accounts that must NEVER mix identity A's
 * state with identity B's), and network/5xx (an exponential retry ladder that
 * must never log a user out because the backend blinked).
 */
import { act, render, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import analytics from "@/lib/analytics";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { AuthProvider } from "@/contexts/AuthContext";
import { useAuth } from "@/hooks/useAuth";
import { STORED_ACCOUNTS_KEY } from "@/services/storedAccounts";
import type { UserResponse } from "@/types/auth";

import {
  makeBannedUser,
  makeStoredAccount,
  makeSuspendedUser,
  makeUser,
  seedAuthToken,
  seedStoredAccounts,
} from "@/test/factories/user";
import { stubLocation, type LocationStub } from "@/test/fakes/browser";
import { failingLocalStorage } from "@/test/fakes/storage";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { advance, freezeAt, type FreezeHandle } from "@/test/support/time";

/**
 * Every case here mounts a real provider and waits on MSW. Vitest's default 5 s
 * budget is comfortable in isolation but not when the whole FE suite runs in
 * parallel inside the container, so each case gets explicit headroom.
 */
const SLOW = 20_000;
const slowIt = (name: string, fn: () => void | Promise<void>) => it(name, fn, SLOW);

/* ------------------------------------------------------------------ *
 * Probe
 * ------------------------------------------------------------------ */

function Probe() {
  const auth = useAuth();
  return (
    <div>
      <span data-testid="loading">{String(auth.isLoading)}</span>
      <span data-testid="authed">{String(auth.isAuthenticated)}</span>
      <span data-testid="email">{auth.user?.email ?? "-"}</span>
      <span data-testid="accounts">
        {auth.storedAccounts.map((a) => a.email).join("|") || "-"}
      </span>
      <span data-testid="status">
        {auth.userStatus
          ? `${auth.userStatus.type}/${auth.userStatus.reason}/${auth.userStatus.subscriptionPaused}`
          : "-"}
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

const settled = () =>
  waitFor(() => expect(screen.getByTestId("loading")).toHaveTextContent("false"));

/** `/auth/me` answered by the Bearer token — the only way to prove the cascade. */
function meByToken(map: Record<string, UserResponse | number>) {
  return http.get(api("/api/auth/me"), ({ request }) => {
    const token = request.headers.get("Authorization")?.replace(/^Bearer /, "") ?? "";
    const entry = map[token];
    if (entry === undefined) {
      return HttpResponse.json({ detail: "Not authenticated" }, { status: 401 });
    }
    if (entry === 0) return HttpResponse.error();
    if (typeof entry === "number") {
      return HttpResponse.json({ detail: "boom" }, { status: entry });
    }
    return HttpResponse.json(entry);
  });
}

let location: LocationStub;

beforeEach(() => {
  location = stubLocation("http://localhost:3000/app");
});

/* ------------------------------------------------------------------ *
 * cold boot
 * ------------------------------------------------------------------ */

describe("AuthProvider cold boot", () => {
  slowIt("A signed-out browser never asks the backend who it is", async () => {
    const requests = captureRequests();

    mount();
    await settled();

    expect(screen.getByTestId("authed")).toHaveTextContent("false");
    // A wasted /auth/me on every anonymous page view is both a latency and a
    // rate-limit cost on the marketing/blog routes, which are the busiest.
    expect(await requests.count("/api/auth/me")).toBe(0);
  });


  slowIt("A banned account is never authenticated — the block screen owns the session", async () => {
    seedAuthToken("tokA");
    server.use(
      meByToken({
        tokA: makeBannedUser({ status_reason: "spam", subscription_paused: true }),
      }),
    );

    mount();
    await settled();

    // user === null is what keeps every authenticated route unreachable; the
    // reason/subscriptionPaused pair is what the block screen renders.
    expect(screen.getByTestId("authed")).toHaveTextContent("false");
    expect(screen.getByTestId("email")).toHaveTextContent("-");
    expect(screen.getByTestId("status")).toHaveTextContent("banned/spam/true");
  });

  slowIt("A suspension with no server-side reason leaves the words to the block screen (BannedPage has its own line)", async () => {
    seedAuthToken("tokA");
    server.use(meByToken({ tokA: makeSuspendedUser({ status_reason: null }) }));

    mount();
    await settled();

    expect(screen.getByTestId("status")).toHaveTextContent(
      "suspended//false",
    );
  });
});

/* ------------------------------------------------------------------ *
 * the 401 cascade
 * ------------------------------------------------------------------ */

describe("AuthProvider 401 cascade", () => {

  slowIt("When every stored token is dead the browser is left cleanly signed out", async () => {
    seedStoredAccounts([
      makeStoredAccount({ email: "a@test.postory", token: "tokA" }),
      makeStoredAccount({ email: "b@test.postory", token: "tokB" }),
    ]);
    server.use(meByToken({}));

    mount();
    await settled();

    expect(screen.getByTestId("authed")).toHaveTextContent("false");
    expect(screen.getByTestId("accounts")).toHaveTextContent("-");
    expect(localStorage.getItem("auth_token")).toBeNull();
  });

  slowIt("A transient failure on the NEXT token resolves unauthenticated instead of spinning", async () => {
    seedStoredAccounts([
      makeStoredAccount({ email: "a@test.postory", token: "tokA" }),
      makeStoredAccount({ email: "b@test.postory", token: "tokB" }),
    ]);
    // tokA -> 401 (absent from the map), tokB -> network error.
    server.use(meByToken({ tokB: 0 }));

    mount();
    // apiRequest retries an idempotent GET's network error twice (700 ms, then
    // 2 s), so this is the slow branch on purpose.
    await waitFor(() => expect(screen.getByTestId("loading")).toHaveTextContent("false"), {
      timeout: 8000,
    });

    expect(screen.getByTestId("authed")).toHaveTextContent("false");
    // B stays active: the user can retry without re-entering credentials.
    expect(localStorage.getItem("auth_token")).toBe("tokB");
  });
});

/* ------------------------------------------------------------------ *
 * the 5xx retry ladder
 * ------------------------------------------------------------------ */

describe("AuthProvider retry ladder", () => {
  let clock: FreezeHandle;

  beforeEach(() => {
    clock = freezeAt();
  });
  afterEach(() => {
    clock.restore();
  });

  /** Move the fake clock inside React's act scope. */
  const tick = (ms: number) =>
    act(async () => {
      await advance(ms);
    });

  /** Let MSW + the fetch promise chain settle WITHOUT moving the clock. */
  async function settleIo() {
    for (let i = 0; i < 10; i++) await tick(0);
  }

  /**
   * 500, not 503: `apiRequest` transparently re-issues an idempotent GET once
   * after 700 ms for 502/503/504 only, which would double every rung and make
   * the ladder's timing unreadable. 500 exercises the identical AuthContext
   * branch with exactly one request per attempt.
   */
  function failingMe(failures: number, user: UserResponse) {
    const state = { calls: 0 };
    let left = failures;
    const handler = http.get(api("/api/auth/me"), () => {
      state.calls++;
      if (left > 0) {
        left--;
        return HttpResponse.json({ detail: "boom" }, { status: 500 });
      }
      return HttpResponse.json(user);
    });
    return { handler, state };
  }

  slowIt("A backend blip is ridden out on a 2/4/8/16 s ladder and the token is never touched", async () => {
    const user = makeUser({ email: "a@test.postory" });
    seedAuthToken("tokA");
    const me = failingMe(4, user);
    server.use(me.handler);

    mount();

    await settleIo();
    expect(me.state.calls).toBe(1);
    // Nothing fires early — a tighter ladder would hammer a struggling backend.
    await tick(1900);
    await settleIo();
    expect(me.state.calls).toBe(1);
    await tick(200);
    await settleIo();
    expect(me.state.calls).toBe(2);
    await tick(4000);
    await settleIo();
    expect(me.state.calls).toBe(3);
    await tick(8000);
    await settleIo();
    expect(me.state.calls).toBe(4);
    await tick(16000);
    await settleIo();
    expect(me.state.calls).toBe(5);

    expect(screen.getByTestId("email")).toHaveTextContent("a@test.postory");
    expect(localStorage.getItem("auth_token")).toBe("tokA");
  });

  slowIt("After the ladder is exhausted the token SURVIVES — an outage must not sign everyone out", async () => {
    seedAuthToken("tokA");
    const me = failingMe(99, makeUser());
    server.use(me.handler);

    mount();
    // 2 + 4 + 8 + 16 + 32 s of ladder, then give up.
    for (const step of [0, 2000, 4000, 8000, 16000, 32000]) {
      await tick(step);
      await settleIo();
    }

    expect(me.state.calls).toBe(6);
    expect(screen.getByTestId("loading")).toHaveTextContent("false");
    expect(screen.getByTestId("authed")).toHaveTextContent("false");
    expect(localStorage.getItem("auth_token")).toBe("tokA");
  });

  slowIt("Unmounting mid-ladder cancels the pending retry", async () => {
    seedAuthToken("tokA");
    const me = failingMe(99, makeUser());
    server.use(me.handler);

    const view = mount();
    await settleIo();
    expect(me.state.calls).toBe(1);

    view.unmount();
    await tick(70_000);
    await settleIo();

    // A leaked timer here would keep polling a dead backend from an unmounted
    // tree for the rest of the session.
    expect(me.state.calls).toBe(1);
  });
});

/* ------------------------------------------------------------------ *
 * hostile storage
 * ------------------------------------------------------------------ */

describe("AuthProvider in a storage-hostile browser", () => {
  slowIt("Mounts unauthenticated when localStorage throws on access (X / Facebook WebViews)", async () => {
    // Restored inside the test: setup.ts's afterEach calls localStorage.clear(),
    // which would itself throw while the hostile getter is installed.
    const storage = failingLocalStorage("throw-on-access");
    try {
      mount();
      await settled();

      expect(screen.getByTestId("authed")).toHaveTextContent("false");
      expect(screen.getByTestId("accounts")).toHaveTextContent("-");
    } finally {
      storage.restore();
    }
  });
});
