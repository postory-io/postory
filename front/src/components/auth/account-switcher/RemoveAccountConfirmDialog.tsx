"use client";

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { FormattedMessage, useIntl } from "react-intl";
import type { StoredAccount } from "@/services/storedAccounts";

interface Props {
  open: boolean;
  account: StoredAccount | null;
  onCancel: () => void;
  onConfirm: () => void;
}

/**
 * Confirms removal of a stored (non-active) account from the in-browser
 * switcher. Note: this only forgets the token client-side — the JWT is
 * not denylisted on the backend (no logout endpoint), which matches the
 * existing single-account logout semantics.
 */
export function RemoveAccountConfirmDialog({
  open,
  account,
  onCancel,
  onConfirm,
}: Props) {
  const intl = useIntl();
  return (
    <AlertDialog
      open={open}
      onOpenChange={(next) => {
        if (!next) onCancel();
      }}
    >
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>
            {intl.formatMessage({
              id: "account_switcher.remove_title",
              defaultMessage: "Log out of this account?",
            })}
          </AlertDialogTitle>
          <AlertDialogDescription>
            {account ? (
              <FormattedMessage
                id="account_switcher.remove_body"
                defaultMessage="You'll be logged out of {email} on this browser. Sign in again any time to add it back."
                values={{
                  email: <strong className="text-foreground break-all">{account.email}</strong>,
                }}
              />
            ) : (
              intl.formatMessage({
                id: "account_switcher.remove_body_generic",
                defaultMessage:
                  "You'll be logged out of this account on this browser. Sign in again any time to add it back.",
              })
            )}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>
            {intl.formatMessage({ id: "common.cancel", defaultMessage: "Cancel" })}
          </AlertDialogCancel>
          <AlertDialogAction onClick={onConfirm}>
            {intl.formatMessage({ id: "sidebar.log_out", defaultMessage: "Log out" })}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
