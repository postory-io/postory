"use client";

import Link from "next/link";
import { useIntl } from "react-intl";

import type { SessionPlan } from "@/services/studioPlan";

const LINK = "rounded-sm text-foreground underline underline-offset-4 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

/** How many of the chat's channels are gone, where that is the case. */
export function PlanDisconnectedNote({ count }: { count: number }) {
  const { formatMessage } = useIntl();
  return (
    <span>
      {formatMessage(
        {
          id: "studio.plan.disconnected",
          defaultMessage: "{count, plural, one {# channel of this chat is} other {# channels of this chat are}} no longer connected.",
        },
        { count },
      )}
    </span>
  );
}

/**
 * Why the list has less than the chat would expect: a channel no longer connected,
 * posting slots off on every channel shown (with the way to turn them on).
 */
export function PlanNotes({ plan, channels }: { plan: SessionPlan; channels: readonly string[] }) {
  const { formatMessage } = useIntl();
  const shown = plan.accounts.filter((account) => channels.length === 0 || channels.includes(account.id));
  const off = shown.length > 0 && shown.every((account) => plan.slotsOff?.includes(account.id));
  const disconnected = plan.disconnected ?? 0;
  if (!off && disconnected === 0) return null;
  return (
    <div className="flex flex-col gap-1 pt-3 text-xs text-dim" data-testid="studio-plan-notes">
      {disconnected > 0 && (
        <p>
          <PlanDisconnectedNote count={disconnected} />{" "}
          <Link href="/settings/channels" className={LINK}>
            {formatMessage({ id: "studio.plan.open_channels", defaultMessage: "Open channels" })}
          </Link>
        </p>
      )}
      {off && (
        <p>
          {formatMessage(
            {
              id: "studio.plan.slots_off",
              defaultMessage: "No free slots: posting slots are off for {count, plural, one {this channel} other {these channels}}.",
            },
            { count: shown.length },
          )}{" "}
          <Link href={shown.length === 1 ? `/accounts/${shown[0].id}#posting-slots` : "/settings/channels"} className={LINK}>
            {formatMessage({ id: "studio.plan.slots_settings", defaultMessage: "Turn them on" })}
          </Link>
        </p>
      )}
    </div>
  );
}
