/**
 * The server half of the `useAuth` contract.
 *
 * `providerContracts.test.tsx` pins the client half — a missing `AuthProvider`
 * throws a named error, because there it is a wiring bug worth failing on.
 * This file pins the opposite for a server render.
 *
 * It stubs `window` away rather than switching the file to Vitest's `node`
 * environment: the shared `src/test/setup.ts` dereferences `window` at import
 * time, so a node-environment file cannot even load. Stubbing the global to
 * `undefined` reproduces the only thing the hook actually branches on —
 * `typeof window === "undefined"` is true for a global that holds `undefined`.
 *
 * Why the server differs: the marketing header's nav is a client component that
 * calls `useAuth` only to choose between the signed-in and signed-out links.
 * Twice a bot's POST to `/` rendered it with the context absent,
 * and the throw turned that nav-link decision into a 500 on the landing page.
 * A signed-out render is not a fallback invented to paper over it — it is what
 * a mounted `AuthProvider` itself produces on the server, since every path that
 * sets a user reads `localStorage`.
 */
import { renderToString } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AuthContext, type AuthContextType } from "@/contexts/AuthContext";
import { useAuth } from "@/hooks/useAuth";

/** Stands in for the header nav: reads auth only to pick which links to show. */
function NavProbe() {
  const { isAuthenticated, isLoading, user, storedAccounts } = useAuth();
  // One interpolation, not four: React separates adjacent text nodes with
  // `<!-- -->` in server output, which would break a substring assertion.
  const state = [
    isAuthenticated ? "signed-in" : "signed-out",
    isLoading ? "loading" : "ready",
    user === null ? "no-user" : "user",
    String(storedAccounts.length),
  ].join("/");
  return <span>{state}</span>;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("useAuth during SSR", () => {
  it("renders signed-out rather than throwing when the provider is missing", () => {
    vi.stubGlobal("window", undefined);

    expect(() => renderToString(<NavProbe />)).not.toThrow();
    expect(renderToString(<NavProbe />)).toContain(
      "signed-out/loading/no-user/0",
    );
  });

  it("still reads a provided context on the server", () => {
    // Guards against the fallback shadowing a real provider.
    vi.stubGlobal("window", undefined);

    const value = {
      user: { id: "u1" },
      isAuthenticated: true,
      isLoading: false,
      userStatus: null,
      storedAccounts: [{ userId: "u1" }],
      login: async () => ({}),
      loginWithGoogle: async () => ({}),
      logout: () => {},
      switchAccount: () => {},
      removeAccount: () => {},
      refreshUser: async () => {},
    } as unknown as AuthContextType;

    const html = renderToString(
      <AuthContext.Provider value={value}>
        <NavProbe />
      </AuthContext.Provider>,
    );
    expect(html).toContain("signed-in/ready/user/1");
  });

  it("still throws on the client, where a missing provider is a real bug", () => {
    expect(() => renderToString(<NavProbe />)).toThrow(
      "useAuth must be used within an AuthProvider",
    );
  });
});
