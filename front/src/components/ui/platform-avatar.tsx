"use client";

import type { ReactNode } from "react";

import { AccountAvatar } from "@/components/ui/account-avatar";
import { NeutralPlatformBadge, PlatformBadge } from "@/components/ui/platform-badge";
import { VerifiedBadge } from "@/components/ui/verified-badge";
import { cn } from "@/lib/utils";
import { atHandle } from "@/lib/platformNames";

/**
 * One badge scale for the whole app, so an account looks the same in a
 * dropdown, a history row and a report header. The 22px and 32px tiers
 * reproduce the two implementations this component replaced (the Home scope
 * switcher and the connected-accounts card).
 */
function badgeGeometry(size: number): { badge: number; icon: number } {
  if (size <= 18) return { badge: 11, icon: 7 };
  if (size <= 24) return { badge: 14, icon: 10 };
  if (size <= 34) return { badge: 16, icon: 12 };
  if (size <= 48) return { badge: 18, icon: 12 };
  return { badge: 24, icon: 16 };
}

export interface PlatformAvatarProps {
  /** Platform slug. Unknown or missing → no badge, just the avatar. */
  platform?: string | null;
  avatarUrl?: string | null;
  username?: string | null;
  /** Account's display name. Drives the avatar's initials fallback (and its
   *  colour) when there is no image — a handle alone collides far too often. */
  displayName?: string | null;
  size?: number;
  /** Applied to the avatar circle itself — a ring belongs here, not on the
   *  wrapper, which is only as tall as the avatar but paints a pill around the
   *  initials fallback. */
  className?: string;
  wrapperClassName?: string;
  /** Pick the badge tier as if the avatar were this size — a smaller badge
   *  where the avatar is crowded, e.g. an overlapping stack. */
  badgeSize?: number;
  deferUntilVisible?: boolean;
}

/**
 * An account's avatar with its platform glyph badged on the bottom-right.
 *
 * This is how an account is identified everywhere — the badge replaces the
 * platform's *name* in meta lines, so `@handle` carries the identity and the
 * row stays readable at a glance.
 */
export function PlatformAvatar({
  platform,
  avatarUrl,
  username,
  displayName,
  size = 32,
  className,
  wrapperClassName,
  badgeSize,
  deferUntilVisible,
}: PlatformAvatarProps) {
  const { badge, icon } = badgeGeometry(badgeSize ?? size);

  const avatar = (
    <AccountAvatar
      avatarUrl={avatarUrl}
      username={username}
      displayName={displayName}
      size={size}
      className={className}
      deferUntilVisible={deferUntilVisible}
      badged={!!platform}
    />
  );

  // The wrapper is rendered even without a badge so callers can put layout
  // classes on `wrapperClassName` once and have them apply either way.
  return (
    <span
      className={cn("relative inline-flex shrink-0", wrapperClassName)}
      style={{ width: size, height: size }}
    >
      {avatar}
      <PlatformBadge
        platform={platform}
        size={badge}
        iconSize={icon}
        className="absolute -bottom-0.5 -right-0.5"
        // A network with no mark yet still shows it is one.
        fallback={platform ? <NeutralPlatformBadge size={badge} className="absolute -bottom-0.5 -right-0.5" /> : null}
      />
    </span>
  );
}

export interface AccountIdentityProps extends PlatformAvatarProps {
  verifiedType?: string | null;
  /** Second line under the handle (follower count, owner email, …). */
  secondary?: ReactNode;
  /** Rendered inline after the handle — status pills, tier chips. */
  trailing?: ReactNode;
  labelClassName?: string;
  containerClassName?: string;
}

/**
 * The account row every picker and dropdown option is built from: badged
 * avatar, `@handle`, verified tick. Kept in one place so the element order
 * can't drift apart again across the pickers.
 */
export function AccountIdentity({
  verifiedType,
  secondary,
  trailing,
  labelClassName,
  containerClassName,
  size = 22,
  ...avatarProps
}: AccountIdentityProps) {
  // No @handle: the account's name (a Telegram chat), else its network's name.
  const handle = avatarProps.username || avatarProps.displayName || avatarProps.platform
    ? atHandle(avatarProps.username, avatarProps.platform, avatarProps.displayName)
    : "";

  return (
    <span className={cn("flex min-w-0 items-center gap-2", containerClassName)}>
      <PlatformAvatar size={size} {...avatarProps} />
      <span className="flex min-w-0 flex-col">
        <span
          className={cn(
            "inline-flex min-w-0 items-center gap-0.5 truncate text-sm font-medium text-foreground",
            labelClassName,
          )}
        >
          <span data-slot="account-handle" className="ltr-run truncate">
            {handle}
          </span>
          <VerifiedBadge type={verifiedType} className="size-3.5" />
          {trailing}
        </span>
        {secondary && (
          <span className="truncate text-xs text-muted-foreground">{secondary}</span>
        )}
      </span>
    </span>
  );
}
