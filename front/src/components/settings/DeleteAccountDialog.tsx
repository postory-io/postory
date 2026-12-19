"use client";

import { useEffect, useState } from "react";
import { Loader2 } from "lucide-react";
import { FormattedMessage, useIntl } from "react-intl";
import { toast } from "sonner";

import { useAuth } from "@/hooks/useAuth";
import { failedActionText } from "@/lib/apiErrorText";
import { deleteAccount } from "@/services/auth";
import { getSubscription } from "@/services/billing";
import { Button } from "@/components/ui/button";
import { cloudLines } from "@/lib/cloudLines";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";

interface DeleteAccountDialogProps {
  label?: string;
  variant?: "destructive" | "ghost" | "outline";
  className?: string;
  testId?: string;
  /** Avoid a duplicate billing request when the parent already loaded it. */
  hasActiveSubscription?: boolean;
}

/** Shared permanent-deletion escape for Settings and the signup wizard. */
export function DeleteAccountDialog({
  label,
  variant = "destructive",
  className,
  testId,
  hasActiveSubscription: knownActiveSubscription,
}: DeleteAccountDialogProps) {
  const intl = useIntl();
  const { user, logout } = useAuth();
  // The subscription read refuses an unverified email (401): not asked, the
  // backend's own billing cleanup on delete still runs.
  const unverified = user?.is_email_verified === false;
  const [isDeleting, setIsDeleting] = useState(false);
  const [fetchedActiveSubscription, setFetchedActiveSubscription] = useState(false);
  const hasActiveSubscription =
    knownActiveSubscription ?? fetchedActiveSubscription;

  useEffect(() => {
    if (knownActiveSubscription !== undefined || unverified) return;
    let active = true;
    getSubscription()
      .then((sub) => {
        if (!active) return;
        setFetchedActiveSubscription(
          ["active", "trialing", "past_due"].includes(
            sub.subscription_status ?? "",
          ),
        );
      })
      .catch(() => {
        // The warning is helpful but non-blocking; deletion still performs its
        // own fail-closed billing cleanup on the backend.
      });
    return () => {
      active = false;
    };
  }, [knownActiveSubscription, unverified]);

  const onDelete = async () => {
    setIsDeleting(true);
    try {
      await deleteAccount();
      // The account is gone: land on the home page, not on /login?next=… under
      // "Welcome back"; another stored account still takes over at /app. Both
      // are full page loads, so the landing shows "Account deleted."
      // (AccountDeletedNotice), not a toast here.
      logout({ signedOutTo: "/", accountDeleted: true });
    } catch (error) {
      toast.error(failedActionText(error, intl, intl.formatMessage({ id: "settings.delete_account.failed", defaultMessage: "Failed to delete account." })));
      setIsDeleting(false);
    }
  };

  return (
    <AlertDialog>
      <AlertDialogTrigger asChild>
        <Button
          type="button"
          variant={variant}
          className={className}
          disabled={isDeleting}
          data-testid={testId}
        >
          {isDeleting && <Loader2 className="mr-2 size-4 animate-spin" />}
          {label ?? (
            <FormattedMessage id="settings.delete_account.trigger" defaultMessage="Remove Account" />
          )}
        </Button>
      </AlertDialogTrigger>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>
            <FormattedMessage
              id="settings.delete_account.title"
              defaultMessage="Delete your Postory account?"
            />
          </AlertDialogTitle>
          <AlertDialogDescription>
            <FormattedMessage
              id="settings.delete_account.description"
              defaultMessage="This cannot be undone. It permanently removes your account, connected channels, AI profiles, and all saved data."
            />
            {hasActiveSubscription && cloudLines.deleteSubscriptionWarning && (
              <span className="mt-2 block font-medium text-block-text">
                {cloudLines.deleteSubscriptionWarning(intl.formatMessage)}
              </span>
            )}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel disabled={isDeleting}>
            <FormattedMessage id="settings.delete_account.keep" defaultMessage="Keep Account" />
          </AlertDialogCancel>
          <AlertDialogAction
            data-testid="delete-account-confirm"
            onClick={() => void onDelete()}
            disabled={isDeleting}
            variant="danger"
          >
            {isDeleting && <Loader2 className="mr-2 size-4 animate-spin" />}
            <FormattedMessage id="settings.delete_account.confirm" defaultMessage="Delete Account" />
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
