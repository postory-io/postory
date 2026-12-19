import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { navigateSameRoute } from "./sameRouteNav";

// The sidebar's link to the page already open with a query.
function NavLink({ href, onNavigated }: { href: string; onNavigated?: (handled: boolean) => void }) {
  return (
    <a
      href={href}
      onClick={(event) => {
        const handled = navigateSameRoute(event, href);
        if (!handled) event.preventDefault(); // jsdom cannot follow a real link
        onNavigated?.(handled);
      }}
    >
      nav
    </a>
  );
}

function openAt(url: string) {
  window.history.replaceState(null, "", url);
}

describe("navigateSameRoute", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    openAt("/");
  });

  it("pushes the bare path when the page is open with a query", () => {
    openAt("/app/settings?tab=channels");
    const push = vi.spyOn(window.history, "pushState");
    const onNavigated = vi.fn();
    render(<NavLink href="/app/settings" onNavigated={onNavigated} />);

    fireEvent.click(screen.getByText("nav"));

    expect(onNavigated).toHaveBeenCalledWith(true);
    expect(push).toHaveBeenCalledWith(null, "", "/app/settings");
    expect(window.location.pathname + window.location.search).toBe("/app/settings");
  });

  it("pushes when only the hash differs", () => {
    openAt("/studio#x");
    const push = vi.spyOn(window.history, "pushState");
    render(<NavLink href="/studio" />);

    fireEvent.click(screen.getByText("nav"));

    expect(push).toHaveBeenCalledWith(null, "", "/studio");
  });

  it.each([
    ["another page", "/calendar?x=1", "/studio"],
    ["the very URL already open", "/studio", "/studio"],
  ])("leaves %s to next/link", (_case, at, href) => {
    openAt(at);
    const push = vi.spyOn(window.history, "pushState");
    const onNavigated = vi.fn();
    render(<NavLink href={href} onNavigated={onNavigated} />);

    fireEvent.click(screen.getByText("nav"));

    expect(onNavigated).toHaveBeenCalledWith(false);
    expect(push).not.toHaveBeenCalled();
  });

  it.each([
    ["ctrl", { ctrlKey: true }],
    ["meta", { metaKey: true }],
    ["shift", { shiftKey: true }],
    ["alt", { altKey: true }],
  ])("leaves a %s-click (new tab or window) to the browser", (_key, modifiers) => {
    openAt("/studio?x=1");
    const push = vi.spyOn(window.history, "pushState");
    const onNavigated = vi.fn();
    render(<NavLink href="/studio" onNavigated={onNavigated} />);

    fireEvent.click(screen.getByText("nav"), modifiers);

    expect(onNavigated).toHaveBeenCalledWith(false);
    expect(push).not.toHaveBeenCalled();
    expect(window.location.search).toBe("?x=1");
  });
});
