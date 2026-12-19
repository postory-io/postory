import { act, fireEvent, render } from "@testing-library/react";
import { hydrateRoot } from "react-dom/client";
import { renderToString } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { controllableIntersectionObserver } from "@/test/fakes/browser";
import {
  AccountAvatar,
  avatarFallback,
  avatarToneClass,
  isExpiredMetaAvatarUrl,
} from "./account-avatar";

describe("AccountAvatar external image guardrails", () => {
  afterEach(() => vi.useRealTimers());

  it("recognizes only expired Meta CDN signatures", () => {
    const now = 2_000_000_000_000;
    const expired = Math.floor(now / 1000 - 60).toString(16);
    const future = Math.floor(now / 1000 + 60).toString(16);

    expect(
      isExpiredMetaAvatarUrl(
        `https://scontent.cdninstagram.com/avatar.jpg?oe=${expired}`,
        now,
      ),
    ).toBe(true);
    expect(
      isExpiredMetaAvatarUrl(
        `https://scontent.cdninstagram.com/avatar.jpg?oe=${future}`,
        now,
      ),
    ).toBe(false);
    expect(
      isExpiredMetaAvatarUrl(
        `https://pbs.twimg.com/avatar.jpg?oe=${expired}`,
        now,
      ),
    ).toBe(false);
    // A Threads avatar proxied through Next's optimizer is read through to its URL.
    const proxied = (oe: string) =>
      `/_next/image?url=${encodeURIComponent(`https://scontent-x.cdninstagram.com/a.jpg?oe=${oe}`)}&w=96&q=75`;
    expect(isExpiredMetaAvatarUrl(proxied(expired), now)).toBe(true);
    expect(isExpiredMetaAvatarUrl(proxied(future), now)).toBe(false);
    expect(isExpiredMetaAvatarUrl("/avatars/a.jpg", now)).toBe(false);
  });

  it("uses initials without requesting an already-expired Meta avatar", () => {
    const { container } = render(
      <AccountAvatar
        avatarUrl="https://scontent.cdninstagram.com/avatar.jpg?oe=1"
        username="tester"
      />,
    );

    expect(container.querySelector("img")).not.toBeInTheDocument();
    expect(container).toHaveTextContent("TE");
  });

  it("does not mount a deferred image until its row is visible", () => {
    const observer = controllableIntersectionObserver();
    const { container } = render(
      <AccountAvatar
        avatarUrl="https://cdn.bsky.app/img/avatar/plain/example"
        username="sky"
        deferUntilVisible
      />,
    );

    expect(container.querySelector("img")).not.toBeInTheDocument();
    act(() => observer.trigger(true));
    expect(container.querySelector("img")).toHaveAttribute(
      "src",
      "https://cdn.bsky.app/img/avatar/plain/example",
    );
  });

  it("falls back once a visible external avatar fails", () => {
    const { container } = render(
      <AccountAvatar
        avatarUrl="https://pbs.twimg.com/profile_images/broken.jpg"
        username="xuser"
      />,
    );
    const image = container.querySelector("img");

    expect(image).toBeInTheDocument();
    fireEvent.error(image!);
    expect(container.querySelector("img")).not.toBeInTheDocument();
    expect(container).toHaveTextContent("XU");
  });

  it("retries one mounted instance after the shared failure TTL", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-01-01T00:00:00Z"));
    const avatarUrl = "https://pbs.twimg.com/profile_images/retry-once.jpg";
    const { container } = render(
      <>
        <AccountAvatar avatarUrl={avatarUrl} username="first" />
        <AccountAvatar avatarUrl={avatarUrl} username="second" />
      </>,
    );

    fireEvent.error(container.querySelector("img")!);
    expect(container.querySelectorAll("img")).toHaveLength(0);

    act(() => vi.advanceTimersByTime(5 * 60_000));
    expect(container.querySelectorAll("img")).toHaveLength(1);

    fireEvent.load(container.querySelector("img")!);
    expect(container.querySelectorAll("img")).toHaveLength(2);
  });

  it("falls back when a server-rendered avatar failed before hydration", async () => {
    // The browser finished the request with no pixels before React attached
    // onError, so no error event ever reaches it.
    const avatarUrl = "https://pbs.twimg.com/profile_images/dead-before-hydration.jpg";
    const element = <AccountAvatar avatarUrl={avatarUrl} username="xuser" />;
    const container = document.createElement("div");
    container.innerHTML = renderToString(element);
    document.body.appendChild(container);
    expect(container.querySelector("img")).toBeInTheDocument();
    vi.spyOn(HTMLImageElement.prototype, "complete", "get").mockReturnValue(true);
    vi.spyOn(HTMLImageElement.prototype, "naturalWidth", "get").mockReturnValue(0);

    let root: ReturnType<typeof hydrateRoot> | undefined;
    await act(async () => {
      root = hydrateRoot(container, element, { onRecoverableError: () => {} });
    });

    expect(container.querySelector("img")).not.toBeInTheDocument();
    expect(container).toHaveTextContent("XU");
    act(() => root!.unmount());
    container.remove();
    vi.restoreAllMocks();
  });

  it("keeps a server-rendered avatar that loaded before hydration", async () => {
    const avatarUrl = "https://pbs.twimg.com/profile_images/loaded-before-hydration.jpg";
    const element = <AccountAvatar avatarUrl={avatarUrl} username="xuser" />;
    const container = document.createElement("div");
    container.innerHTML = renderToString(element);
    document.body.appendChild(container);
    vi.spyOn(HTMLImageElement.prototype, "complete", "get").mockReturnValue(true);
    vi.spyOn(HTMLImageElement.prototype, "naturalWidth", "get").mockReturnValue(400);

    let root: ReturnType<typeof hydrateRoot> | undefined;
    await act(async () => {
      root = hydrateRoot(container, element);
    });

    expect(container.querySelector("img")).toBeInTheDocument();
    act(() => root!.unmount());
    container.remove();
    vi.restoreAllMocks();
  });
});

/** The fallback disc is the component's only element when no image renders. */
function disc(container: HTMLElement): HTMLElement {
  return container.firstElementChild as HTMLElement;
}

function initialsOf(displayName?: string | null, username?: string | null) {
  const { container } = render(
    <AccountAvatar displayName={displayName} username={username} />,
  );
  return container.textContent;
}

describe("AccountAvatar initials", () => {
  it("prefers the display name over the handle", () => {
    // The bug this fixes: every demo account is `demo_*`, so a handle-derived
    // disc read "DE" on nine consecutive rows.
    expect(initialsOf("Jules M.", "demo_jules")).toBe("JM");
    expect(initialsOf("Sage P.", "demo_sage")).toBe("SP");
    expect(initialsOf("Madison", "demo_madison")).toBe("MA");
  });

  it("skips empty tokens and leading punctuation", () => {
    expect(initialsOf("Jules   Mercer")).toBe("JM");
    expect(initialsOf("  .jules   'mercer  ")).toBe("JM");
    expect(initialsOf('"Madison"')).toBe("MA");
  });

  it("takes whole code points, not half a surrogate pair", () => {
    // Array.from, not charAt: a lone high surrogate renders as a tofu box.
    expect(initialsOf("🔥 Jules")).toBe("🔥J");
    expect(initialsOf("🔥🎉")).toBe("🔥");
    expect(initialsOf("Жанна Кук")).toBe("ЖК");
    expect(initialsOf("Жанна")).toBe("ЖА");
    expect(initialsOf("東京")).toBe("東京");
  });

  it("falls back to the handle, then to a question mark", () => {
    expect(initialsOf(null, "tester")).toBe("TE");
    expect(initialsOf("", "@tester")).toBe("TE");
    // A name that yields nothing usable is not a name.
    expect(initialsOf("…", "tester")).toBe("TE");
    expect(initialsOf(null, null)).toBe("?");
    expect(initialsOf("   ", "  ")).toBe("?");
  });
});

describe("AccountAvatar fallback colour", () => {
  it("is a pure function of the identity string", () => {
    // Same string ⇒ same tone, always — the disc is rendered on the server too,
    // so an index- or random-based pick would be a hydration mismatch.
    for (const identity of ["Jules M.", "demo_jules", "", "🔥"]) {
      expect(avatarToneClass(identity)).toBe(avatarToneClass(identity));
    }
    const first = render(<AccountAvatar displayName="Jules M." />);
    const second = render(<AccountAvatar displayName="Jules M." />);
    expect(disc(first.container).className).toBe(disc(second.container).className);
  });

  it("spreads colliding handles across the palette", () => {
    const names = [
      "Jules M.", "Sage P.", "Madison", "Devon R.", "Harper L.",
      "Quinn A.", "Rowan T.", "Skyler B.", "Emerson K.",
    ];
    const tones = new Set(
      names.map((name) => {
        const { container } = render(
          <AccountAvatar displayName={name} username="demo_account" />,
        );
        return disc(container).className;
      }),
    );
    // Nine identical handles, at least four distinct discs — the point of the fix.
    expect(tones.size).toBeGreaterThanOrEqual(4);
  });

  it("keys the colour on whichever string produced the initials", () => {
    // No usable name ⇒ initials AND colour both come from the handle.
    expect(avatarFallback("…", "tester")).toEqual({
      initials: "TE",
      identity: "tester",
    });
    expect(avatarFallback("Jules M.", "tester").identity).toBe("Jules M.");
  });

  it("pairs every tone with a fixed foreground", () => {
    // Contrast is fixed at build time (see FALLBACK_TONES) — this only guards
    // against a tone landing without its foreground and inheriting the theme's.
    for (const identity of ["a", "bb", "ccc", "dddd", "e", "ff", "g", "hh", "i", "jj"]) {
      expect(avatarToneClass(identity)).toMatch(/^bg-(spot|\[#[0-9a-f]{6}\]) text-(white|spot-ink|\[#141413\])$/);
    }
  });
});
