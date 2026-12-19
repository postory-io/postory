"use client";

import dynamic from "next/dynamic";
import { FormattedMessage, useIntl } from "react-intl";

import { Button } from "@/components/ui/button";
import type { TokenResponse } from "@/types/auth";
import { Hint } from "@/components/ui/tooltip";
import { GOOGLE_CLIENT_ID } from "@/edition/signIn";

interface GoogleAuthButtonProps {
  /** Asked on click, before anything starts: true stops it here (an app's built-in browser, `useInAppSignIn`). */
  onHold?: () => boolean;
  /** Fires synchronously when the user clicks the Google button — before
   *  the OAuth popup opens. Use this to snapshot state for rollback. */
  onStart?: () => void;
  onSuccess?: (response: TokenResponse) => void | Promise<void>;
  onError?: (error: string) => void;
  disabled?: boolean;
  next?: string | null;
  /** The page's `?ref`, kept on a new account as `signup_source`. */
  source?: string | null;
}

// Inner component that uses the Google OAuth hook
const GoogleAuthButtonInner = dynamic(
  () =>
    import("./GoogleAuthButtonInner").then((mod) => mod.GoogleAuthButtonInner),
  {
    ssr: false,
    loading: () => (
      <Button
        type="button"
        variant="outline"
        className="h-12 w-full gap-3 border-line2 bg-background text-[12.5px] hover:border-spot-text hover:bg-transparent hover:text-spot-text"
        disabled
      >
        <img src="/icons/google-color.svg" alt="" className="size-5" />
        <FormattedMessage
          id="auth.continue_with_google"
          defaultMessage="Continue with Google"
        />
      </Button>
    ),
  }
);

export function GoogleAuthButton(props: GoogleAuthButtonProps) {
  const intl = useIntl();
  const clientId = GOOGLE_CLIENT_ID;

  // If no client ID is configured, show disabled button
  if (!clientId) {
    return (
      <Hint content={intl.formatMessage({ id: "auth.google.not_configured", defaultMessage: "Google OAuth not configured" })} wrapperClassName="w-full">
        <Button
          type="button"
          variant="outline"
          className="h-12 w-full gap-3 border-line2 bg-background text-[12.5px] hover:border-spot-text hover:bg-transparent hover:text-spot-text"
          disabled
        >
          <img src="/icons/google-color.svg" alt="" className="size-5" />
          <FormattedMessage
            id="auth.continue_with_google"
            defaultMessage="Continue with Google"
          />
        </Button>
      </Hint>
    );
  }

  return <GoogleAuthButtonInner clientId={clientId} {...props} />;
}
