import { render } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { XSignInReturnRedirect } from "@/components/auth/XSignInReturnRedirect";
import { stashAddAccountSnapshot } from "@/lib/addAccountRedirect";
import { markSameTabLaunch, peekSameTabLaunch } from "@/services/connectors";

const replace = vi.fn();
let pathname = "/blog/how-to-find-videos-on-x";
vi.mock("next/navigation", () => ({
  usePathname: () => pathname,
  useRouter: () => ({ replace }),
}));

describe("XSignInReturnRedirect", () => {
  beforeEach(() => {
    replace.mockClear();
    sessionStorage.clear();
    localStorage.clear();
    pathname = "/blog/how-to-find-videos-on-x";
    window.history.replaceState({}, "", pathname);
  });

  it("sends a Back that landed on another page to /register, marker kept", () => {
    markSameTabLaunch("x", "form", "x_signup");
    render(<XSignInReturnRedirect />);
    expect(replace).toHaveBeenCalledWith("/register");
    expect(peekSameTabLaunch()).toBeDefined();
  });

  it("sends an x_login Back to /login", () => {
    markSameTabLaunch("x", "form", "x_login");
    render(<XSignInReturnRedirect />);
    expect(replace).toHaveBeenCalledWith("/login");
  });

  it("leaves /welcome's marker and a missing marker alone", () => {
    render(<XSignInReturnRedirect />);
    markSameTabLaunch("x", "form", "welcome");
    window.dispatchEvent(new Event("pageshow"));
    expect(replace).not.toHaveBeenCalled();
  });

  it("does nothing on /register", () => {
    pathname = "/register";
    window.history.replaceState({}, "", pathname);
    markSameTabLaunch("x", "form", "x_signup");
    render(<XSignInReturnRedirect />);
    expect(replace).not.toHaveBeenCalled();
  });

  it("a signed-in visitor stays where they are, the marker dropped: the sign-in finished", () => {
    localStorage.setItem("auth_token", "t");
    pathname = "/welcome";
    window.history.replaceState({}, "", pathname);
    markSameTabLaunch("x", "direct", "x_signup");
    render(<XSignInReturnRedirect />);
    expect(replace).not.toHaveBeenCalled();
    expect(peekSameTabLaunch()).toBeUndefined();
  });

  it("an add-account Back is still sent to /login, signed in as they are", () => {
    localStorage.setItem("auth_token", "t");
    stashAddAccountSnapshot();
    markSameTabLaunch("x", "form", "x_login");
    render(<XSignInReturnRedirect />);
    expect(replace).toHaveBeenCalledWith("/login");
  });

  it("ignores a forgotten marker past the window", () => {
    sessionStorage.setItem(
      "postory_oauth_same_tab_launch",
      JSON.stringify({ platform: "x", launch: "form", entryPoint: "x_signup", startedAt: Date.now() - 31 * 60_000 }),
    );
    render(<XSignInReturnRedirect />);
    expect(replace).not.toHaveBeenCalled();
  });
});
