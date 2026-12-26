"use client";
import type { ReactElement } from "react";

import { UserX } from "lucide-react";
import { useIntl } from "react-intl";
import { PlatformAvatar } from "@/components/ui/platform-avatar";
import { NeutralPlatformBadge, PlatformBadge } from "@/components/ui/platform-badge";
import { atHandle, platformLabel } from "@/lib/platformNames";
import { cn } from "@/lib/utils";
import type { CalendarPostItem } from "@/types/calendar";
import { Hint } from "@/components/ui/tooltip";

/** What an avatar of the stack reads: a calendar row, or any account shaped like one (the posts list). */
export type AvatarRow = Pick<
  CalendarPostItem,
  | "id"
  | "socialConnectionId"
  | "socialConnectionUsername"
  | "socialConnectionDisplayName"
  | "socialConnectionPlatform"
  | "socialConnectionAvatarUrl"
>;

/** How many avatars a card stacks before "+N". */
const MAX_STACK = 3;
/** First on top (a wider card stacks up to five). */
const Z_STACK = ["z-[5]", "z-[4]", "z-[3]", "z-[2]", "z-[1]"];

/** The accounts' hint: each on its own line, its network's logo then its name. */
function AccountsHint({ rows, children }: { rows: AvatarRow[]; children: ReactElement }) {
  const list = (
    <ul data-testid="card-account-list" className="flex flex-col gap-1.5">
      {rows.map((r) => (
        <li key={r.id} className="flex items-center gap-2">
          {/* One width for every logo (YouTube's is wider), so the names line up. */}
          <span className="grid w-[18px] shrink-0 place-items-center">
            <PlatformBadge platform={r.socialConnectionPlatform} size={16} fallback={<NeutralPlatformBadge size={16} />} />
          </span>
          <span className="min-w-0 leading-snug">
            {atHandle(r.socialConnectionUsername, r.socialConnectionPlatform, r.socialConnectionDisplayName)}
            <span className="sr-only"> · {platformLabel(r.socialConnectionPlatform)}</span>
          </span>
        </li>
      ))}
    </ul>
  );
  return (
    // On a menu's surface: the logos are drawn for it (a black one is lost on the plain bubble).
    <Hint content={rows.length > 0 ? list : null} tapToOpen={false} className="border border-line2 bg-card text-card-foreground">
      {children}
    </Hint>
  );
}

/**
 * The accounts a card posts as: each one's avatar with its network badge
 * (`PlatformAvatar`, the badge from `platform-badge.tsx`), overlapping, up to
 * three then "+N". A draft headed to several accounts shows its primary plus
 * the count of the rest; a post with no account the no-account glyph.
 */
export function CardAvatars({
  rows,
  extra = 0,
  size,
  max = MAX_STACK,
  vertical = false,
  className,
}: {
  /** The rows (accounts) behind the card. */
  rows: AvatarRow[];
  /** Accounts beyond `rows` (a multi-account draft's other targets). */
  extra?: number;
  /** Avatar diameter, px. */
  size: number;
  /** Avatars shown before "+N". */
  max?: number;
  /** Stack downwards (the posts list's avatar column) rather than across. */
  vertical?: boolean;
  className?: string;
}) {
  const intl = useIntl();
  const withAccount = rows.filter((r) => r.socialConnectionId || r.socialConnectionUsername);
  if (withAccount.length === 0 && extra === 0) {
    const label = intl.formatMessage({ id: "calendar.card.no_account_yet", defaultMessage: "No channel yet" });
    return (
      <Hint content={label} tapToOpen={false}>
        <span
          data-testid="card-no-account"
          aria-label={label}
          className={cn("grid shrink-0 place-items-center rounded-full bg-panel text-faint", className)}
          style={{ width: size, height: size }}
        >
          <UserX className="size-3" />
        </span>
      </Hint>
    );
  }
  const shown = withAccount.slice(0, max);
  const more = withAccount.length - shown.length + extra;
  return (
    <AccountsHint rows={withAccount}>
      <span data-testid="card-avatars" className={cn("isolate inline-flex shrink-0 items-center", vertical && "flex-col gap-1", className)}>
        {shown.map((r, i) => (
          <PlatformAvatar
            key={r.id}
            platform={r.socialConnectionPlatform}
            avatarUrl={r.socialConnectionAvatarUrl}
            username={r.socialConnectionUsername}
            displayName={r.socialConnectionDisplayName}
            size={size}
            // A crowded stack takes the smaller badge tier.
            badgeSize={shown.length > 1 ? Math.min(size, 18) : undefined}
            className="ring-2 ring-card"
            // Each lies over the next, so no network badge is covered.
            wrapperClassName={cn(i > 0 && !vertical && "-ml-1.5", Z_STACK[i])}
            deferUntilVisible
          />
        ))}
        {more > 0 && (
          <span
            data-more
            className={cn(!vertical && "-ml-1", "grid shrink-0 place-items-center rounded-full bg-panel px-1 font-mono text-[9px] font-semibold leading-none text-dim ring-2 ring-card")}
            style={{ minWidth: size, height: size }}
          >
            {intl.formatMessage({ id: "calendar.card.more_accounts", defaultMessage: "+{count}" }, { count: more })}
          </span>
        )}
      </span>
    </AccountsHint>
  );
}

/**
 * The networks a post goes to, as their logos in a row:
 * one tile per network in the card's order, up to
 * `max` then "+N", every account by handle on hover. A post with no account
 * yet shows the no-account glyph.
 */
export function CardNetworks({
  rows,
  extra = 0,
  size = 14,
  max = 4,
  className,
}: {
  rows: AvatarRow[];
  /** Accounts beyond `rows` (a multi-account draft's other targets). */
  extra?: number;
  /** Tile size, px. */
  size?: number;
  /** Logos shown before "+N". */
  max?: number;
  className?: string;
}) {
  const intl = useIntl();
  const withAccount = rows.filter((r) => r.socialConnectionId || r.socialConnectionUsername);
  if (withAccount.length === 0 && extra === 0) {
    const label = intl.formatMessage({ id: "calendar.card.no_account_yet", defaultMessage: "No channel yet" });
    return (
      <Hint content={label} tapToOpen={false}>
        <span
          data-testid="card-no-account"
          aria-label={label}
          role="img"
          className={cn("grid shrink-0 place-items-center rounded-full bg-panel text-faint", className)}
          style={{ width: size, height: size }}
        >
          <UserX style={{ width: size - 4, height: size - 4 }} />
        </span>
      </Hint>
    );
  }
  const platforms = [...new Set(withAccount.map((r) => r.socialConnectionPlatform ?? ""))];
  const shown = platforms.slice(0, max);
  const more = platforms.length - shown.length + extra;
  const names = withAccount
    .map((r) => `${atHandle(r.socialConnectionUsername, r.socialConnectionPlatform, r.socialConnectionDisplayName)} · ${platformLabel(r.socialConnectionPlatform)}`)
    .join(", ");
  return (
    <AccountsHint rows={withAccount}>
      <span data-testid="card-networks" aria-label={names} role="img" className={cn("inline-flex min-w-0 shrink-0 items-center gap-1", className)}>
        {shown.map((p) => (
          <PlatformBadge
            key={p}
            platform={p}
            size={size}
            iconSize={Math.round(size * 0.68)}
            fallback={<NeutralPlatformBadge size={size} className="ring-inset" />}
          />
        ))}
        {more > 0 && (
          <span
            data-more
            className="grid shrink-0 place-items-center rounded-full bg-panel px-1 font-mono text-[9px] font-semibold leading-none text-dim"
            style={{ minWidth: size, height: size }}
          >
            {intl.formatMessage({ id: "calendar.card.more_accounts", defaultMessage: "+{count}" }, { count: more })}
          </span>
        )}
      </span>
    </AccountsHint>
  );
}
