"use client";
import { format } from "date-fns";
import type { ComponentProps } from "react";
import { useIntl } from "react-intl";
import { PlatformAvatar } from "@/components/ui/platform-avatar";
import { Hint } from "@/components/ui/tooltip";
import { atHandle, platformLabel } from "@/lib/platformNames";
import { cn } from "@/lib/utils";
import { formatClock } from "./timeFormat";

/** What a slot row reads of an account: a connector, or the Studio Plan's. */
interface SlotAccount {
  id: string;
  platform?: string | null;
  platform_username?: string | null;
  platform_display_name?: string | null;
  platform_avatar_url?: string | null;
}

/**
 * A free posting slot (the Calendar's Day, the Studio's Plan): faint, the time
 * and the accounts it is free on; a click picks it, or opens the menu it is the
 * trigger of (`menu`: the button's own props). With neither it is no control.
 */
export function FreeSlotRow({
  at,
  accounts,
  avatars = true,
  onPick,
  menu,
  className,
}: {
  at: Date;
  accounts: SlotAccount[];
  /** Its accounts shown (off where there is only one). */
  avatars?: boolean;
  onPick?: () => void;
  menu?: ComponentProps<"button">;
  className?: string;
}) {
  const intl = useIntl();
  const time = formatClock(format(at, "HH:mm:ss"), intl.locale);
  const who = accounts.map((c) => `${atHandle(c.platform_username ?? null, c.platform ?? null, c.platform_display_name)} · ${platformLabel(c.platform ?? null)}`).join(", ");
  const label = intl.formatMessage(
    { id: "calendar.slot.free", defaultMessage: "Free posting slot at {time} — {accounts}" },
    { time, accounts: who },
  );
  const look = cn("flex w-full min-w-0 items-center gap-2 rounded-md border border-dashed border-line2 px-2 py-1 text-left text-[11.5px] text-faint transition-colors pointer-coarse:min-h-10", className);
  const content = (
    <>
      <span className="shrink-0 font-mono tabular-nums">{time}</span>
      <span className="min-w-0 truncate">
        {intl.formatMessage({ id: "calendar.slot.free_short", defaultMessage: "Free slot" })}
      </span>
      {avatars && (
        <span className="ml-auto flex shrink-0 -space-x-1.5">
          {accounts.slice(0, 4).map((c) => (
            <PlatformAvatar
              key={c.id}
              platform={c.platform ?? null}
              avatarUrl={c.platform_avatar_url ?? null}
              username={c.platform_username ?? null}
              displayName={c.platform_display_name}
              size={16}
              deferUntilVisible
            />
          ))}
        </span>
      )}
    </>
  );
  if (!onPick && !menu) {
    return (
      <div data-testid="calendar-free-slot" data-at={at.toISOString()} role="group" aria-label={label} className={look}>
        {content}
      </div>
    );
  }
  return (
    <Hint content={label} wrapperClassName="grid w-full">
      <button
        type="button"
        data-testid="calendar-free-slot"
        data-at={at.toISOString()}
        aria-label={label}
        {...menu}
        onClick={(e) => {
          e.stopPropagation();
          menu?.onClick?.(e);
          onPick?.();
        }}
        className={cn(look, "hover:border-spot-text hover:text-spot-text")}
      >
        {content}
      </button>
    </Hint>
  );
}
