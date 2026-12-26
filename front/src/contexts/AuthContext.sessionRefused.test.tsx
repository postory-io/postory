/**
 * A token refused mid-session. A tab open when its token expired would keep
 * polling 401s: every read empty, never signed out. The provider re-checks the
 * session with /auth/me on a credentials 401 and reloads into the boot cascade
 * when /me refuses it too.
 *
 * The real provider and the real `services/api` fetch wrapper; MSW answers HTTP,
 * `window.location` is doubled (jsdom cannot reload).
 */
import { act, render, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AuthProvider } from "@/contexts/AuthContext";
import { useAuth } from "@/hooks/useAuth";
import { apiRequest } from "@/services/api";
import { deleteAccount } from "@/services/auth";
import { makeUser, seedAuthToken } from "@/test/factories/user";
import { stubLocation, type LocationStub } from "@/test/fakes/browser";
import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";

const SLOW = 20_000;

function Probe() {
  const auth = useAuth();
  return <span data-testid="email">{auth.user?.email ?? "-"}</span>;
}

let location: LocationStub;
let meAlive: boolean;
let meCalls: number;
const user = makeUser({ is_email_verified: true });

beforeEach(() => {
  location = stubLocation("http://localhost:3000/app");
  meAlive = true;
  meCalls = 0;
  seedAuthToken("tok-a");
  server.use(
    http.get(api("/api/auth/me"), () => {
      meCalls += 1;
      return meAlive
        ? HttpResponse.json(user)
        : HttpResponse.json({ detail: "Could not validate credentials" }, { status: 401 });
    }),
    http.get(api("/api/home/setup"), () =>
      HttpResponse.json({ detail: "Could not validate credentials" }, { status: 401 }),
    ),
    http.get(api("/api/usage/me"), () =>
      HttpResponse.json({ detail: "Email not verified", code: "email_not_verified" }, { status: 401 }),
    ),
  );
});

afterEach(() => {
  vi.restoreAllMocks();
});

async function mountSignedIn() {
  render(
    <AuthProvider>
      <Probe />
    </AuthProvider>,
  );
  await waitFor(() => expect(screen.getByTestId("email")).toHaveTextContent(user.email));
  await act(async () => {}); // the provider listens for a refusal from its effect, after this paint
  const bootCalls = meCalls;
  return () => meCalls - bootCalls;
}

const read = (path: string) => apiRequest(path).catch(() => undefined);

describe("a token refused while a user is shown", () => {
  it("expired: /auth/me refuses it too, so the tab reloads into the boot cascade, once", async () => {
    const checks = await mountSignedIn();
    meAlive = false; // the token expired while the tab stayed open

    await Promise.all([read("/api/home/setup"), read("/api/home/setup")]);

    await waitFor(() => expect(location.reload).toHaveBeenCalledTimes(1), { timeout: 4000 }); // a loaded suite is slow
    expect(checks()).toBe(1);
  }, SLOW);

  it("live: a route refusing a session /auth/me accepts reports it once and never reloads", async () => {
    const errors = vi.spyOn(console, "error").mockImplementation(() => {});
    const checks = await mountSignedIn();

    await read("/api/home/setup");
    await waitFor(() => expect(checks()).toBe(1));
    await read("/api/home/setup"); // inside the minute: no second /me

    await waitFor(() =>
      expect(errors.mock.calls.filter((c) => c[0] === "A live session was refused:")).toHaveLength(1),
    );
    expect(checks()).toBe(1);
    expect(location.reload).not.toHaveBeenCalled();
  }, SLOW);

  it("an email_not_verified 401 is no session refusal: no /me, no reload", async () => {
    const checks = await mountSignedIn();
    meAlive = false;

    await read("/api/usage/me");
    await new Promise((r) => setTimeout(r, 50));

    expect(checks()).toBe(0);
    expect(location.reload).not.toHaveBeenCalled();
  }, SLOW);

  it("a token another tab already replaced is the storage listener's, not this check's", async () => {
    const checks = await mountSignedIn();
    meAlive = false;
    server.use(
      http.get(api("/api/home/setup"), () => {
        localStorage.setItem("auth_token", "tok-b"); // moved while the request was out
        return HttpResponse.json({ detail: "Could not validate credentials" }, { status: 401 });
      }),
    );

    await read("/api/home/setup");
    await new Promise((r) => setTimeout(r, 50));

    expect(checks()).toBe(0);
    expect(location.reload).not.toHaveBeenCalled();
  }, SLOW);

  it("the account being deleted here: a poll's 401 before the DELETE answers never reloads", async () => {
    const checks = await mountSignedIn();
    let answer = () => {};
    const answered = new Promise<void>((resolve) => (answer = resolve));
    server.use(
      http.delete(api("/api/auth/account"), async () => {
        meAlive = false; // the row is gone; the answer is still on its way
        await answered;
        return new HttpResponse(null, { status: 204 });
      }),
    );

    const deletion = deleteAccount();
    await waitFor(() => expect(meAlive).toBe(false));
    await read("/api/home/setup");
    await new Promise((r) => setTimeout(r, 50));
    expect(checks()).toBe(0);
    expect(location.reload).not.toHaveBeenCalled();

    answer();
    await deletion;
    await read("/api/home/setup"); // over: a refusal is a dead session again
    await waitFor(() => expect(location.reload).toHaveBeenCalledTimes(1), { timeout: 4000 });
  }, SLOW);
});
