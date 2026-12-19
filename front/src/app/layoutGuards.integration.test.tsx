/**
 * The client-side auth gate, across every layout that implements one.
 *
 * WHY THIS IS ONE FILE: the gates are near-duplicates written at
 * different times, so they have silently drifted apart. A per-layout test proves
 * each one does *something*; only a shared expectation table proves they agree —
 * and the disagreements below are exactly the bugs that reach users (a banned
 * account bounced to /login with no explanation instead of being told why).
 *
 * NOT A SECURITY BOUNDARY. These gates are convenience only: the backend rejects
 * a banned user with 403 in `app/api/deps.py`. Nothing here may ever be cited as
 * a reason to relax that check — the whole client is attacker-controlled.
 *
 * FIDELITY NOTE: the real provider (`contexts/AuthContext.tsx:82-92`) sets
 * `user = null` AND `userStatus = {...}` for a banned/suspended account, so
 * `isAuthenticated` is FALSE while restricted. Every "banned" row below uses
 * that combination; a fixture with `isAuthenticated: true` + `userStatus` would
 * be a state the app can never be in and would test fiction.
 *
 * The app shell (sidebar/header/showcase) is mocked: it is not the subject, it
 * fans out into a dozen data hooks, and the question here is only ever
 * "children or not".
 */
import { describe, expect, it, vi } from "vitest";

import { renderWith } from "@/test/render/providers";
import { mockRouter } from "@/test/setup";
import { makeUser } from "@/test/factories/user";
import type { AuthOptions } from "@/test/render/providers";

vi.mock("@/components/layout/AppSidebar", async () => {
  const { createElement } = await import("react");
  return { AppSidebar: () => createElement("div", { "data-testid": "app-sidebar" }) };
});
vi.mock("@/components/layout/topbar/TopBarFrame", async () => {
  const { createElement } = await import("react");
  return { TopBarFrame: () => createElement("div", { "data-testid": "app-header" }) };
});
vi.mock("@/components/auth/AuthShowcase", async () => {
  const { createElement } = await import("react");
  return { AuthShowcase: () => createElement("div", { "data-testid": "auth-showcase" }) };
});

import ProtectedLayout from "@/app/[lang]/(protected)/layout";
import SettingsLayout from "@/app/[lang]/settings/layout";
import AuthLayout from "@/app/[lang]/(auth)/layout";

type LayoutId = "protected" | "settings" | "auth";

const LAYOUTS: Record<LayoutId, (props: { children: React.ReactNode }) => React.ReactNode> = {
  protected: ProtectedLayout,
  settings: SettingsLayout,
  auth: AuthLayout,
};

/** The layouts that wrap the signed-in app shell and should be identical (/app lives in `(protected)`). */
const SHELL_LAYOUTS: LayoutId[] = ["protected", "settings"];
const ALL_LAYOUTS = Object.keys(LAYOUTS) as LayoutId[];

type StateId = "loading" | "anon" | "authed" | "adminUser" | "banned" | "suspended";

const STATES: Record<StateId, AuthOptions> = {
  loading: { user: null, isLoading: true },
  anon: { user: null },
  authed: { user: makeUser({ is_admin: false }) },
  adminUser: { user: makeUser({ is_admin: true }) },
  // user === null is what the real provider does for a restricted account.
  banned: {
    user: null,
    userStatus: { type: "banned", reason: "Spam", subscriptionPaused: false },
  },
  suspended: {
    user: null,
    userStatus: { type: "suspended", reason: "Under review", subscriptionPaused: true },
  },
};

interface Outcome {
  /** The route's own content reached the user. */
  children: boolean;
  /** The "your account is restricted" explanation was shown. */
  bannedPage: boolean;
  /** Exactly one navigation, or none at all. */
  nav: ["push" | "replace", string] | null;
}

const CHILDREN_ONLY: Outcome = { children: true, bannedPage: false, nav: null };
const HELD: Outcome = { children: false, bannedPage: false, nav: null };
const TO_LOGIN: Outcome = { children: false, bannedPage: false, nav: ["replace", "/login"] };
const EXPLAINED: Outcome = { children: false, bannedPage: true, nav: null };

/**
 * THE table. Every divergence between two rows of the same column is a
 * behaviour difference a user can hit; keep it visible rather than hiding it
 * behind per-layout files.
 *
 * The `banned`/`suspended` column is the remaining inconsistency. `(protected)`
 * (and /app with it) and `(auth)` tell a restricted user what happened; `settings` still
 * treats them as signed out and bounces them to /login, where logging back in
 * loops them straight back — reported, not silently accepted. (The old `/s/[id]`
 * shell is gone — chats live under `(protected)/studio` now.)
 */
const MATRIX: Record<LayoutId, Record<StateId, Outcome>> = {
  protected: {
    loading: HELD,
    anon: TO_LOGIN,
    authed: CHILDREN_ONLY,
    adminUser: CHILDREN_ONLY,
    banned: EXPLAINED,
    suspended: EXPLAINED,
  },
  settings: {
    loading: HELD,
    anon: TO_LOGIN,
    authed: CHILDREN_ONLY,
    adminUser: CHILDREN_ONLY,
    banned: TO_LOGIN,
    suspended: TO_LOGIN,
  },
  auth: {
    // The sign-in screen is the one layout whose job is to serve anonymous
    // users, so `anon` renders the form and `authed` sends them into the app.
    loading: HELD,
    anon: CHILDREN_ONLY,
    // The redirect is an effect; the form stays mounted for that render.
    authed: { children: true, bannedPage: false, nav: ["replace", "/app"] },
    adminUser: { children: true, bannedPage: false, nav: ["replace", "/app"] },
    banned: EXPLAINED,
    suspended: EXPLAINED,
  },
};

const CHILD = "route-content";

function renderLayout(id: LayoutId, state: StateId) {
  const Layout = LAYOUTS[id];
  return renderWith(<Layout>{<div data-testid={CHILD} />}</Layout>, { auth: STATES[state] });
}

function assertOutcome(id: LayoutId, state: StateId, screen: typeof import("@testing-library/react").screen) {
  const expected = MATRIX[id][state];
  const label = `${id} layout / ${state}`;

  expect(screen.queryByTestId(CHILD) !== null, `${label}: children rendered?`).toBe(
    expected.children,
  );

  const heading = screen.queryByRole("heading", { level: 1 });
  const showsBanned = heading !== null && /banned|suspended/i.test(heading.textContent ?? "");
  expect(showsBanned, `${label}: restriction explained?`).toBe(expected.bannedPage);

  if (expected.nav) {
    const [method, path] = expected.nav;
    expect(mockRouter[method], `${label}: ${method}(${path})`).toHaveBeenCalledTimes(1);
    expect(mockRouter[method]).toHaveBeenCalledWith(path);
    const other = method === "push" ? "replace" : "push";
    expect(mockRouter[other], `${label}: must not also ${other}`).not.toHaveBeenCalled();
  } else {
    expect(mockRouter.push, `${label}: must not navigate`).not.toHaveBeenCalled();
    expect(mockRouter.replace, `${label}: must not navigate`).not.toHaveBeenCalled();
  }
}

const CELLS = ALL_LAYOUTS.flatMap((layout) =>
  (Object.keys(STATES) as StateId[]).map((state) => ({ layout, state })),
);

describe("auth gate parity across every layout that has one", () => {
  it.each(CELLS)("$layout layout, $state session", async ({ layout, state }) => {
    const { screen } = await import("@testing-library/react");
    renderLayout(layout, state);
    assertOutcome(layout, state, screen);
  });
});

describe("the app-shell layouts must not drift apart", () => {
  /**
   * WHY: these are copy-paste siblings. If someone hardens one of them
   * (adds a `userStatus` branch, changes /login to /signin), this fails until
   * they move together — which is the only mechanism keeping them honest.
   */
  it("agree on every session state except the known ban divergence", () => {
    for (const state of ["loading", "anon", "authed", "adminUser"] as StateId[]) {
      const outcomes = SHELL_LAYOUTS.map((id) => JSON.stringify(MATRIX[id][state]));
      expect(new Set(outcomes).size, `shell layouts disagree on "${state}"`).toBe(1);
    }
  });

  it("still leaves a restricted user unexplained in settings — a live defect", () => {
    // Pinned deliberately. When someone fixes it, this test fails and they
    // flip the MATRIX rows; it must never be possible to fix it silently.
    expect(MATRIX.protected.banned, "protected should explain the restriction").toEqual(EXPLAINED);
    expect(MATRIX.settings.banned, "settings still bounces a banned user to /login").toEqual(TO_LOGIN);
  });
});

describe("no layout leaks the route content to a user it just redirected", () => {
  /**
   * WHY: the redirect is a `useEffect`, so a layout that returns `children`
   * unconditionally would flash the real dashboard for one paint — long enough
   * to screenshot, and long enough for the child's own data fetches to fire
   * with a token the gate had already decided not to trust.
   */
  it.each(ALL_LAYOUTS.filter((id) => id !== "auth"))(
    "%s renders nothing for an anonymous visitor it sends away",
    async (id) => {
      const { screen } = await import("@testing-library/react");
      renderLayout(id, "anon");
      expect(screen.queryByTestId(CHILD)).toBeNull();
      expect(screen.queryByTestId("app-sidebar")).toBeNull();
    },
  );
});
