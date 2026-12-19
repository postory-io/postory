"use client";

import Link from "next/link";
import { ChevronDown, UserPlus } from "lucide-react";
import { useIntl } from "react-intl";

import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { PlatformAvatar } from "@/components/ui/platform-avatar";
import { accountHandle, type StudioAccountRef } from "@/components/studio/workspace/types";
import { reconnectChannel } from "@/components/connectors/reconnect";
import { ChannelChecklist, ReconnectDot } from "@/components/post/ChannelChecklist";
import { connectorNeedsReconnect } from "@/lib/connectorStatus";
import type { ConnectorResponse } from "@/types/connector";
import { cn } from "@/lib/utils";
import { cloudLines } from "@/lib/cloudLines";

import { GLASS_POPOVER, TOOL_PILL } from "./glass";

/** How many accounts one chat writes for (`social_connection_ids`, max 5). */
export const MAX_CHAT_ACCOUNTS = 5;
const SHOWN_IN_STACK = 3;

export interface AccountStackPickerProps {
  /** `suspended` (over the plan's account cap): listed but not pickable; one already picked can be removed. */
  /** `token_status` / `requires_reauth`: an account that needs reconnecting is marked (still pickable: only publishing needs it). */
  accounts: Array<StudioAccountRef & { suspended?: boolean } & Pick<ConnectorResponse, "token_status" | "requires_reauth">>;
  /** Selected ids, the main account first. */
  selectedIds: string[];
  onChange: (ids: string[]) => void;
  /** The last ticked account can't be unticked (an existing chat's default, where new posts go). */
  keepOne?: boolean;
  disabled?: boolean;
}

/**
 * The composer row's left end: "Write for", the accounts new posts go to, as an
 * overlapping avatar stack, picked in a popover (several, up to five; the first
 * picked is the main one). Posts already made keep their own.
 */
export function AccountStackPicker({ accounts, selectedIds, onChange, keepOne, disabled }: AccountStackPickerProps) {
  const { formatMessage } = useIntl();
  const selected = selectedIds
    .map((id) => accounts.find((account) => account.id === id))
    .filter((account): account is AccountStackPickerProps["accounts"][number] => !!account);
  const selectedDead = selected.filter((account) => connectorNeedsReconnect(account));
  const atMax = selectedIds.length >= MAX_CHAT_ACCOUNTS;
  const anySuspended = accounts.some((account) => account.suspended);

  const toggle = (id: string) => {
    if (selectedIds.includes(id)) {
      if (!(keepOne && selectedIds.length === 1)) onChange(selectedIds.filter((x) => x !== id));
    }
    else if (!atMax && !accounts.find((account) => account.id === id)?.suspended) onChange([...selectedIds, id]);
  };

  const writeFor = formatMessage({ id: "studio.composer.accounts_write_for", defaultMessage: "Write for" });
  const triggerLabel = selected.length === 0
    ? formatMessage({ id: "studio.composer.accounts_none", defaultMessage: "Choose channels" })
    : formatMessage(
        { id: "studio.composer.accounts_label", defaultMessage: "New posts go to {handles}" },
        { handles: selected.map(accountHandle).join(", ") },
      );
  const deadLabel = selectedDead.length > 0
    ? formatMessage(
        {
          id: "studio.composer.accounts_need_reconnect",
          defaultMessage: "{handles} {count, plural, one {needs} other {need}} reconnecting before posts can go out.",
        },
        { handles: selectedDead.map(accountHandle).join(", "), count: selectedDead.length },
      )
    : null;
  const needsReconnect = formatMessage({ id: "studio.composer.account_needs_reconnect", defaultMessage: "Needs reconnecting" });

  return (
    <Popover>
      <Tooltip>
        <TooltipTrigger asChild>
          <PopoverTrigger asChild disabled={disabled}>
            <button
              type="button"
              aria-label={deadLabel ? `${triggerLabel}. ${deadLabel}` : triggerLabel}
              data-testid="composer-account-stack"
              className={cn(TOOL_PILL, selected.length > 0 ? "gap-1 pl-2 pr-2" : "max-sm:px-2")}
            >
              {selected.length === 0 ? (
                <>
                  <UserPlus className="size-[18px]" />
                  <span className="hidden sm:inline">{writeFor}</span>
                </>
              ) : (
                <AccountAvatarStack accounts={selected} />
              )}
              <ChevronDown className="size-3.5 text-faint max-sm:hidden" />
            </button>
          </PopoverTrigger>
        </TooltipTrigger>
        <TooltipContent>
          {triggerLabel}
          {deadLabel && <span className="block" data-testid="composer-account-stack-reconnect">{deadLabel}</span>}
        </TooltipContent>
      </Tooltip>
      <PopoverContent
        align="start"
        side="top"
        collisionPadding={8}
        className={cn(GLASS_POPOVER, "flex max-h-[var(--radix-popover-content-available-height)] w-80 flex-col overflow-hidden p-0")}
      >
        <p className="border-b border-glass-line px-3 py-2 text-xs text-faint">
          {/* Of the accounts connected, never of the cap: "1/5" with two connected read as a quota.
              The cap is said at the bottom once reached. */}
          {formatMessage(
            { id: "studio.composer.accounts_selected", defaultMessage: "New posts go to · {count} of {total} selected" },
            { count: selectedIds.length, total: accounts.length },
          )}
        </p>
        <ChannelChecklist
          className="min-h-0 flex-1"
          onToggle={toggle}
          rows={accounts.map((account) => {
            const checked = selectedIds.includes(account.id);
            const suspended = !!account.suspended;
            const dead = !suspended && connectorNeedsReconnect(account);
            return {
              account,
              checked,
              disabled: (!checked && (atMax || suspended)) || (checked && !!keepOne && selectedIds.length === 1),
              reconnect: dead,
              note: dead
                ? { text: needsReconnect, testId: "composer-account-reconnect" }
                : suspended && cloudLines.accountOverPlanLimit
                  ? { text: cloudLines.accountOverPlanLimit(formatMessage), testId: "composer-account-suspended" }
                  : undefined,
              tag: selectedIds[0] === account.id
                ? formatMessage({ id: "studio.composer.account_main", defaultMessage: "Main" })
                : undefined,
              action: dead ? (
                <button
                  type="button"
                  onClick={() => reconnectChannel({ platform: account.platform, connectionId: account.id }, "chat_accounts")}
                  className="text-xs text-ink underline underline-offset-2 hover:text-spot-text"
                >
                  {formatMessage({ id: "studio.composer.account_reconnect", defaultMessage: "Reconnect" })}
                </button>
              ) : undefined,
            };
          })}
        />
        <p className="border-t border-glass-line px-3 py-2 text-[13px] text-dim">
          {atMax
            ? formatMessage({ id: "studio.composer.accounts_max", defaultMessage: "Up to {max} channels in one chat." }, { max: MAX_CHAT_ACCOUNTS })
            : formatMessage({ id: "studio.composer.accounts_hint", defaultMessage: "Fitted to each network's limits and rules." })}
          {anySuspended && (
            <>
              {" "}
              <Link href="/settings/channels" className="underline underline-offset-2 hover:text-ink">
                {formatMessage({ id: "chat_accounts.manage", defaultMessage: "Manage in Channels" })}
              </Link>
            </>
          )}
        </p>
      </PopoverContent>
    </Popover>
  );
}

/**
 * The chat's accounts as overlapping avatars (the first three, then "+N"): the
 * picker's trigger.
 */
export function AccountAvatarStack({ accounts }: {
  accounts: Array<StudioAccountRef & Partial<Pick<ConnectorResponse, "token_status" | "requires_reauth">>>;
}) {
  return (
    <span className="flex items-center">
      {accounts.slice(0, SHOWN_IN_STACK).map((account, index) => (
        <span key={account.id} className={cn("relative inline-flex", index > 0 && "-ml-2")}>
          <PlatformAvatar
            platform={account.platform}
            avatarUrl={account.platform_avatar_url}
            username={account.platform_username}
            displayName={account.platform_display_name}
            size={22}
            badgeSize={14}
            className="ring-2 ring-background"
          />
          {connectorNeedsReconnect(account) && <ReconnectDot />}
        </span>
      ))}
      {accounts.length > SHOWN_IN_STACK && (
        <span className="-ml-1.5 flex h-[22px] min-w-[22px] items-center justify-center rounded-xl border border-line2 bg-panel px-1 font-mono text-[10px] tabular-nums text-dim ring-2 ring-background">
          +{accounts.length - SHOWN_IN_STACK}
        </span>
      )}
    </span>
  );
}
