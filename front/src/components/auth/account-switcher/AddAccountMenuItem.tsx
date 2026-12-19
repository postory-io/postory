"use client";

import { UserPlus } from "lucide-react";
import { useIntl } from "react-intl";
import { DropdownMenuItem } from "@/components/ui/dropdown-menu";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { MAX_ACCOUNTS } from "@/services/storedAccounts";

interface Props {
  isFull: boolean;
  onAdd: () => void;
  /** Tooltip side when the cap is reached. Defaults to "right" (sidebar);
   *  the marketing header passes "left" so it doesn't escape the viewport. */
  tooltipSide?: "left" | "right" | "top" | "bottom";
}

/**
 * "Add account" row for the switcher dropdown. Renders an enabled
 * <DropdownMenuItem> normally, or a disabled item wrapped in a tooltip
 * explaining the cap when the user has hit MAX_ACCOUNTS.
 */
export function AddAccountMenuItem({
  isFull,
  onAdd,
  tooltipSide = "right",
}: Props) {
  const intl = useIntl();
  const label = intl.formatMessage({ id: "account_switcher.add_account", defaultMessage: "Add account" });
  if (isFull) {
    return (
      <Tooltip>
        <TooltipTrigger asChild>
          <div>
            <DropdownMenuItem
              disabled
              className="cursor-not-allowed opacity-50"
            >
              <UserPlus className="mr-2 size-4" />
              {label}
            </DropdownMenuItem>
          </div>
        </TooltipTrigger>
        <TooltipContent side={tooltipSide}>
          {intl.formatMessage(
            {
              id: "account_switcher.full_hint",
              defaultMessage:
                "Up to {max, plural, one {# account} other {# accounts}}. Log out of one first.",
            },
            { max: MAX_ACCOUNTS },
          )}
        </TooltipContent>
      </Tooltip>
    );
  }

  return (
    <DropdownMenuItem
      onSelect={(e) => {
        e.preventDefault();
        onAdd();
      }}
      className="cursor-pointer"
    >
      <UserPlus className="mr-2 size-4" />
      {label}
    </DropdownMenuItem>
  );
}
