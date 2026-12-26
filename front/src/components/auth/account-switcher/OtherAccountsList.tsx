"use client";

import { X } from "lucide-react";
import { useIntl } from "react-intl";
import {
  DropdownMenuItem,
  DropdownMenuSeparator,
} from "@/components/ui/dropdown-menu";
import { AccountAvatar } from "@/components/ui/account-avatar";
import type { StoredAccount } from "@/services/storedAccounts";

interface Props {
  accounts: StoredAccount[];
  onSwitch: (userId: string) => void;
  onRequestRemove: (userId: string) => void;
}

/**
 * Renders the "other stored accounts" rows inside an open
 * <DropdownMenuContent>. Returns null (no separator, no rows) when the
 * list is empty — keeps the menu compact for single-account users.
 */
export function OtherAccountsList({
  accounts,
  onSwitch,
  onRequestRemove,
}: Props) {
  const intl = useIntl();
  if (accounts.length === 0) return null;

  return (
    <>
      <DropdownMenuSeparator />
      {accounts.map((acc) => (
        <DropdownMenuItem
          key={acc.userId}
          data-testid="stored-account"
          data-account-email={acc.email}
          onSelect={(e) => {
            e.preventDefault();
            onSwitch(acc.userId);
          }}
          className="group cursor-pointer gap-3 py-2"
        >
          <AccountAvatar
            avatarUrl={acc.avatarUrl}
            username={acc.email}
            displayName={acc.name}
            size={28}
          />
          <div className="flex flex-col min-w-0 flex-1">
            <span className="truncate text-sm">
              {acc.name || acc.email.split("@")[0]}
            </span>
            <span className="truncate text-xs text-muted-foreground">
              {acc.email}
            </span>
          </div>
          <button
            type="button"
            aria-label={intl.formatMessage(
              { id: "account_switcher.log_out_of", defaultMessage: "Log out of {email}" },
              { email: acc.email },
            )}
            onClick={(e) => {
              e.preventDefault();
              e.stopPropagation();
              onRequestRemove(acc.userId);
            }}
            className="rounded p-1 text-muted-foreground hover:bg-black/10 shrink-0 opacity-0 transition-opacity group-hover:opacity-100 focus-visible:opacity-100 group-hover:text-accent-foreground [@media(hover:none)]:p-2.5 [@media(hover:none)]:opacity-100"
          >
            <X className="size-3.5" />
          </button>
        </DropdownMenuItem>
      ))}
    </>
  );
}
