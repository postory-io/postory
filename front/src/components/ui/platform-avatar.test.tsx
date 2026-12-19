import { renderWithProviders as render } from "@/test/render";
import { describe, expect, it } from "vitest";

import { AccountIdentity, PlatformAvatar } from "./platform-avatar";

/** The badge is `aria-hidden`, so it is addressed structurally, not by role. */
function badgeOf(container: HTMLElement): HTMLElement | null {
  return container.querySelector<HTMLElement>("span[aria-hidden] > svg")
    ?.parentElement ?? null;
}

describe("PlatformAvatar", () => {
  it("uses the same branded Bluesky badge as standalone surfaces", () => {
    const { container } = render(
      <PlatformAvatar platform="bluesky" username="example.bsky.social" size={32} />,
    );
    expect(badgeOf(container)).toHaveClass("bg-[#0560FF]", "text-white");
  });

  it("renders no badge for a missing platform", () => {
    for (const platform of [null, undefined, ""]) {
      const { container } = render(
        <PlatformAvatar platform={platform} username="janet" size={32} />,
      );
      expect(badgeOf(container)).toBeNull();
    }
  });

  it("gives a network it has no mark for a neutral badge, never a crash", () => {
    for (const platform of ["myspace", "constructor"]) {
      const { container } = render(
        <PlatformAvatar platform={platform} username="janet" size={32} />,
      );
      expect(badgeOf(container)).toHaveAttribute("data-platform", "unknown");
      expect(badgeOf(container)!.style.width).toBe("16px");
    }
  });

  it("scales the badge with the avatar, in tiers", () => {
    const sizeOf = (avatar: number) => {
      const { container } = render(
        <PlatformAvatar platform="threads" username="v" size={avatar} />,
      );
      return badgeOf(container)!.style.width;
    };
    // The 22 and 32 tiers reproduce the two implementations this replaced.
    expect(sizeOf(16)).toBe("11px");
    expect(sizeOf(22)).toBe("14px");
    expect(sizeOf(32)).toBe("16px");
    expect(sizeOf(44)).toBe("18px");
    expect(sizeOf(84)).toBe("24px");
  });
});

/** The handle text, without the avatar's initials fallback. */
function label(container: HTMLElement): string | undefined {
  return container.querySelector('[data-slot="account-handle"]')?.textContent?.trim();
}

describe("AccountIdentity", () => {
  it("shows the handle, falling back to the platform when there is none", () => {
    const withHandle = render(
      <AccountIdentity platform="bluesky" username="janet.bsky.social" />,
    );
    // `container.textContent` would also pick up the avatar's initials fallback.
    expect(label(withHandle.container)).toBe("@janet.bsky.social");

    const withoutHandle = render(<AccountIdentity platform="bluesky" />);
    expect(label(withoutHandle.container)).toBe("Bluesky");
  });

  it("renders the verified tick only for a real verification tier", () => {
    // Scoped to each render's own container: repeat renders share one document,
    // so a screen-level query would still see the first tick.
    const tick = (node: HTMLElement) => node.querySelector('[aria-label="Verified"]');

    const verified = render(
      <AccountIdentity platform="x" username="v" verifiedType="blue" />,
    );
    expect(tick(verified.container)).not.toBeNull();

    const plain = render(<AccountIdentity platform="x" username="v" />);
    expect(tick(plain.container)).toBeNull();
  });
});
