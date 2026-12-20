"use client";

import { useIntl } from "react-intl";

import { Button } from "@/components/ui/button";
import {
  ResponsiveModal,
  ResponsiveModalContent,
  ResponsiveModalDescription,
  ResponsiveModalHeader,
  ResponsiveModalTitle,
} from "@/components/ui/responsive-modal";
import { conflictBody } from "@/components/connectors/conflictBody";
import { SUPPORT_EMAIL } from "@/edition/site";
import { parseSignInHint } from "@/lib/signInHint";
import type { SignInHint, SocialAccountConflictDetail } from "@/services/api";

function useConflictCopy(hint: SignInHint | null, reason?: string): string {
  const intl = useIntl();
  const email = hint?.email_masked;
  if (hint?.method === "google" && email) {
    return intl.formatMessage(
      {
        id: "connectors.conflict.owner_google",
        defaultMessage:
          "This channel is connected to another Postory account that signs in with Google ({email}). Sign out, then sign in to that account to use it.",
      },
      { email },
    );
  }
  if (hint?.method === "email" && email) {
    return intl.formatMessage(
      {
        id: "connectors.conflict.owner_email",
        defaultMessage:
          "This channel is connected to another Postory account that signs in with email ({email}). Sign out, then sign in to that account to use it.",
      },
      { email },
    );
  }
  if (hint?.method === "x_same" && email) {
    return intl.formatMessage(
      {
        id: "connectors.conflict.owner_x_same",
        defaultMessage:
          "This X account is connected to another Postory account that signs in with this same X account ({email}). Sign out, then choose Continue with X to open it.",
      },
      { email },
    );
  }
  if (hint?.method === "x" && email) {
    return intl.formatMessage(
      {
        id: "connectors.conflict.owner_x",
        defaultMessage:
          "This channel is connected to another Postory account that signs in with a different X account ({email}). Sign out, then sign in to that account to use it.",
      },
      { email },
    );
  }
  return conflictBody(intl, reason);
}

/**
 * The "account already connected" modal SocialAccountConflictProvider opens. Its
 * own module so the provider, in every page's bundle, loads it on the first
 * conflict only.
 */
export function SocialAccountConflictModal({
  conflict,
  onClose,
  onSwitchAccount,
}: {
  conflict: SocialAccountConflictDetail | null;
  onClose: () => void;
  onSwitchAccount: () => void;
}) {
  const intl = useIntl();
  // Only a hint the copy can name (a masked address) offers the switch.
  const hint = parseSignInHint(conflict?.owner_hint);
  const knownOwner = Boolean(hint?.email_masked);
  const copy = useConflictCopy(knownOwner ? hint : null, conflict?.reason);

  return (
    <ResponsiveModal
      open={conflict !== null}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <ResponsiveModalContent data-testid="social-account-conflict-modal">
        <ResponsiveModalHeader>
          <ResponsiveModalTitle>
            {conflict?.reason
              ? intl.formatMessage({
                  id: "connectors.conflict.title_refused",
                  defaultMessage: "Can't connect this channel",
                })
              : intl.formatMessage({
                  id: "connectors.conflict.title",
                  defaultMessage: "Channel already connected",
                })}
          </ResponsiveModalTitle>
          <ResponsiveModalDescription className="text-sm text-muted-foreground">
            {copy}
          </ResponsiveModalDescription>
        </ResponsiveModalHeader>
        <div className="flex flex-col-reverse flex-wrap gap-2 p-4 pt-4 sm:flex-row sm:justify-end">
          {knownOwner ? (
            <>
              {SUPPORT_EMAIL && <Button variant="outline" asChild>
                <a href={`mailto:${SUPPORT_EMAIL}`}>
                  {intl.formatMessage({
                    id: "connectors.conflict.contact_support",
                    defaultMessage: "Contact support",
                  })}
                </a>
              </Button>}
              <Button onClick={onSwitchAccount} data-testid="social-account-conflict-switch">
                {intl.formatMessage({
                  id: "connectors.conflict.switch_account",
                  defaultMessage: "Switch account",
                })}
              </Button>
            </>
          ) : (
            <>
              <Button variant="outline" onClick={onClose}>
                {intl.formatMessage({
                  id: "connectors.conflict.close",
                  defaultMessage: "Close",
                })}
              </Button>
              {SUPPORT_EMAIL && <Button asChild>
                <a href={`mailto:${SUPPORT_EMAIL}`}>
                  {intl.formatMessage({
                    id: "connectors.conflict.contact_support",
                    defaultMessage: "Contact support",
                  })}
                </a>
              </Button>}
            </>
          )}
        </div>
      </ResponsiveModalContent>
    </ResponsiveModal>
  );
}
