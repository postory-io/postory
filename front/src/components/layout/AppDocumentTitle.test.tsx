/**
 * A signed-in surface's tab title follows the user's language and holds
 * when Next/React later writes the server's English `<title>` text back (they
 * did, after the page's effect, on /welcome).
 */
import { act, render, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ProtectedLayoutClient } from "@/app/[lang]/(protected)/ProtectedLayoutClient";
import { IntlProvider } from "@/components/IntlProvider";
import { AuthContext } from "@/contexts/AuthContext";
import { makeUser } from "@/test/factories/user";
import { makeAuthValue } from "@/test/render/providers";
import { setPathname } from "@/test/setup";

vi.mock("@/components/layout/AppShell", () => ({
  AppShell: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));

const SERVER_APP_TITLE = "AI social media manager | Postory";

/** What React does when the streamed metadata `<title>` commits: rewrite the node's text. */
function serverWritesTitle(text: string) {
  let el = document.head.querySelector("title");
  if (!el) {
    el = document.createElement("title");
    document.head.appendChild(el);
  }
  if (el.firstChild) el.firstChild.nodeValue = text;
  else el.appendChild(document.createTextNode(text));
}

function renderProtected(pathname: string) {
  setPathname(pathname);
  // ProtectedLayoutClient reads useAuth() (its unverified-email gate): a signed-in, verified user.
  return render(
    <AuthContext.Provider value={makeAuthValue({ user: makeUser() })}>
      <IntlProvider>
        <ProtectedLayoutClient>
          <p>page</p>
        </ProtectedLayoutClient>
      </IntlProvider>
    </AuthContext.Provider>,
  );
}

beforeEach(() => {
  localStorage.clear();
  document.head.querySelectorAll("title").forEach((el) => el.remove());
  serverWritesTitle(SERVER_APP_TITLE);
});

describe("signed-in tab title", () => {
  it("a (protected) page shows its own title and keeps it over a later server write", async () => {
    const { unmount } = renderProtected("/accounts/abc");
    await waitFor(() => expect(document.title).toBe("Channels | Postory"));

    act(() => serverWritesTitle(SERVER_APP_TITLE));
    await waitFor(() => expect(document.title).toBe("Channels | Postory"));

    // Leaving the surface releases the tab: the next page's server title stands.
    unmount();
    act(() => serverWritesTitle("Pricing | Postory"));
    await new Promise((r) => setTimeout(r, 0));
    expect(document.title).toBe("Pricing | Postory");
  });

  // Every page had the one marketing title; each now names itself.
  it.each([
    ["/app", "AI Studio | Postory"],
    ["/calendar", "Calendar | Postory"],
    ["/media-library", "Media | Postory"],
    ["/analytics", "Analytics | Postory"],
    ["/accounts/abc", "Channels | Postory"],
    ["/studio/s1", "Chat | Postory"],
    ["/notifications", "Notifications | Postory"],
    // Each Settings section by its own name in the panel.
    ["/settings/general", "General | Postory"],
    ["/settings/channels", "Channels | Postory"],
    ["/settings/ai-apps", "AI agents | Postory"],
    ["/settings/api-keys", "API keys | Postory"],
  ])("%s is titled %s over the server's English", async (pathname, title) => {
    renderProtected(pathname);
    act(() => serverWritesTitle(SERVER_APP_TITLE));
    await waitFor(() => expect(document.title).toBe(title));
  });
});
