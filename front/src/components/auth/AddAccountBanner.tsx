"use client";

import Link from "next/link";
import { useIntl } from "react-intl";
import { Users } from "lucide-react";
import { useAuth } from "@/hooks/useAuth";
import { liftedCapHint, liftsAccountCap } from "@/edition/accountCap";
import { MAX_ACCOUNTS } from "@/services/storedAccounts";

/**
 * Shown above /login and /register forms when arriving via ?addAccount=1
 * from the in-app account switcher. Tells the user they're adding to their
 * existing session rather than replacing it.
 */
export function AddAccountBanner() {
  const intl = useIntl();
  const { user, storedAccounts } = useAuth();
  if (!user) return null;

  const lifted = liftsAccountCap(storedAccounts);
  const slotsLeft = Math.max(0, MAX_ACCOUNTS - storedAccounts.length);

  let hint: string;
  if (lifted) {
    hint = liftedCapHint(intl);
  } else if (slotsLeft > 0) {
    hint = intl.formatMessage(
      {
        id: "auth.add_account.slots_hint",
        defaultMessage:
          "You can store {count, plural, one {# more account} other {# more accounts}} in this browser.",
      },
      { count: slotsLeft },
    );
  } else {
    hint = intl.formatMessage(
      {
        id: "auth.add_account.limit_hint",
        defaultMessage:
          "You're at the {max}-account limit. Log out of one before adding a new one.",
      },
      { max: MAX_ACCOUNTS },
    );
  }

  return (
    <div className="mb-6 rounded-xl border border-line2 border-l-2 border-l-spot-text bg-panel p-3 text-sm">
      <div className="flex items-start gap-2">
        <Users className="size-4 mt-0.5 text-muted-foreground shrink-0" />
        <div className="flex-1 min-w-0">
          <p className="text-foreground">
            {intl.formatMessage(
              {
                id: "auth.add_account.banner",
                defaultMessage:
                  "Adding another account — currently signed in as {email}.",
              },
              { email: <strong className="break-all">{user.email}</strong> },
            )}
          </p>
          <p className="mt-1 text-xs text-muted-foreground">
            {hint}{" "}
            <Link href="/app" className="underline hover:text-spot-text">
              {intl.formatMessage({
                id: "auth.add_account.cancel",
                defaultMessage: "Cancel",
              })}
            </Link>
          </p>
        </div>
      </div>
    </div>
  );
}
