"use client";

import { useIntl } from "react-intl";

import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { PlatformAvatar } from "@/components/ui/platform-avatar";
import { accountHandle, type StudioAccountRef } from "@/components/studio/workspace/types";
import { cn } from "@/lib/utils";

import { chipLabel, spanLabel, updatedLabel } from "./accountSourceText";

/** What account data a reply read: top posts, replies received, or the numbers. */
export type AccountSourceKind = "top_posts" | "received_replies" | "performance";

export interface AccountSourceView {
  accountId: string;
  kind: AccountSourceKind;
  /** How many days back it read. */
  days: number;
  /** The local days (YYYY-MM-DD) of a named span ("in October"); omitted for days back. */
  since?: string;
  until?: string;
  /** How many items it read (posts, replies); omitted for the numbers. */
  count?: number;
  /** When the channel's data it read was last refreshed (ISO). */
  refreshedAt?: string;
}

/**
 * The quiet chip under a reply that leaned on the user's own account data —
 * the KbSourcesButton pattern: avatars and a mono count, and what was read
 * on click. The data is never shown as the reply's words.
 */
export function AccountSourceChip({ sources, accounts }: { sources: AccountSourceView[]; accounts: StudioAccountRef[] }) {
  const intl = useIntl();
  const { formatMessage } = intl;
  if (sources.length === 0) return null;
  const shown = [...new Set(sources.map((source) => source.accountId))]
    .map((id) => accounts.find((account) => account.id === id))
    .filter((account): account is StudioAccountRef => !!account);

  const describe = (source: AccountSourceView) => {
    const span = source.since && source.until ? spanLabel(intl, source.since, source.until) : null;
    switch (source.kind) {
      case "top_posts":
        // days 0: ranked across every saved post (`get_my_performance(all_time)`).
        if (!source.days) {
          return formatMessage(
            { id: "studio.source.top_posts_all_time", defaultMessage: "Top {count, plural, one {# post} other {# posts}}, all time" },
            { count: source.count ?? 0 },
          );
        }
        if (span) {
          return formatMessage(
            { id: "studio.source.top_posts_span", defaultMessage: "Top {count, plural, one {# post} other {# posts}}, {span}" },
            { count: source.count ?? 0, span },
          );
        }
        return formatMessage(
          { id: "studio.source.top_posts", defaultMessage: "Top {count, plural, one {# post} other {# posts}}, last {days} days" },
          { count: source.count ?? 0, days: source.days },
        );
      case "received_replies":
        if (!source.days) {
          return formatMessage(
            { id: "studio.source.received_replies_no_period", defaultMessage: "{count, plural, one {# reply} other {# replies}} you received" },
            { count: source.count ?? 0 },
          );
        }
        return formatMessage(
          { id: "studio.source.received_replies", defaultMessage: "{count, plural, one {# reply} other {# replies}} you received, last {days} days" },
          { count: source.count ?? 0, days: source.days },
        );
      default:
        if (span) {
          return formatMessage({ id: "studio.source.performance_span", defaultMessage: "Your numbers, {span}" }, { span });
        }
        return formatMessage(
          { id: "studio.source.performance", defaultMessage: "Your numbers, last {days} days" },
          { days: source.days },
        );
    }
  };

  return (
    <Popover>
      <PopoverTrigger asChild>
        <button
          type="button"
          data-testid="account-source-chip"
          className="tap-target mt-1 inline-flex min-w-0 max-w-full items-center gap-2 rounded-lg border border-line2 bg-panel px-2 py-1 transition-colors hover:border-spot-text hover:bg-spot-text/[0.05]"
        >
          <span className="flex shrink-0 items-center">
            {shown.map((account, index) => (
              <PlatformAvatar
                key={account.id}
                platform={account.platform}
                avatarUrl={account.platform_avatar_url}
                username={account.platform_username}
                displayName={account.platform_display_name}
                size={16}
                badgeSize={12}
                wrapperClassName={cn(index > 0 && "-ml-1.5")}
                className="ring-1 ring-panel"
              />
            ))}
          </span>
          <span className="min-w-0 text-left text-[11px] text-dim">
            {chipLabel(intl, shown.map((account) => accountHandle(account)), sources.map((source) => source.refreshedAt))}
          </span>
        </button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-80 p-0">
        <p className="border-b border-line2 px-3 py-2 text-[11px] text-faint">
          {formatMessage({ id: "studio.source.title", defaultMessage: "This answer read" })}
        </p>
        <ul className="divide-y divide-line2">
          {sources.map((source, index) => {
            const account = accounts.find((a) => a.id === source.accountId);
            return (
              <li key={`${source.accountId}-${source.kind}-${index}`} className="flex items-center gap-2.5 px-3 py-2">
                <PlatformAvatar
                  platform={account?.platform}
                  avatarUrl={account?.platform_avatar_url}
                  username={account?.platform_username}
                  displayName={account?.platform_display_name}
                  size={20}
                  badgeSize={14}
                />
                <div className="min-w-0">
                  <p className="truncate text-sm text-ink">{describe(source)}</p>
                  <p className="truncate text-[11px] text-faint">
                    {[accountHandle(account), updatedLabel(intl, source.refreshedAt)].filter(Boolean).join(" · ")}
                  </p>
                </div>
              </li>
            );
          })}
        </ul>
        <p className="border-t border-line2 px-3 py-2 text-xs text-dim">
          {formatMessage({ id: "studio.source.note", defaultMessage: "Read from Postory's copy of your posts. Nothing was posted or changed." })}
        </p>
      </PopoverContent>
    </Popover>
  );
}
