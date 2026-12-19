"use client";

import { useEffect, useRef } from "react";
import { useIntl } from "react-intl";
import { toast } from "sonner";

import { ACCOUNT_DELETED_PARAM, takeAccountDeletedMarker } from "@/lib/accountDeletedFlag";

/**
 * Shows "Account deleted." once on the page a self-delete lands on (the
 * `?deleted=1` flag, lib/accountDeletedFlag) and strips the flag from the URL.
 * The flag counts only beside the one-time marker logout leaves in this tab:
 * a crafted `?deleted=1` link is stripped silently, no toast.
 * Mounted after the app's Toaster, so the Toaster is subscribed first.
 */
export function AccountDeletedNotice() {
  const intl = useIntl();
  // null = URL not read yet; true = a toast is owed; false = nothing (more) to show.
  const owed = useRef<boolean | null>(null);

  useEffect(() => {
    if (owed.current === null) {
      const url = new URL(window.location.href);
      const marked = takeAccountDeletedMarker();
      owed.current = marked && url.searchParams.get(ACCOUNT_DELETED_PARAM) === "1";
      if (url.searchParams.has(ACCOUNT_DELETED_PARAM)) {
        url.searchParams.delete(ACCOUNT_DELETED_PARAM);
        window.history.replaceState(window.history.state, "", `${url.pathname}${url.search}${url.hash}`);
      }
    }
    if (!owed.current) return;
    owed.current = false;
    toast.success(
      intl.formatMessage({ id: "settings.delete_account.deleted", defaultMessage: "Account deleted." }),
      { id: "account-deleted" },
    );
  }, [intl]);

  return null;
}
