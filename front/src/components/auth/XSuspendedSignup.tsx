"use client";

import Link from "next/link";
import { useIntl } from "react-intl";

import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { RegisterForm } from "@/components/auth/RegisterForm";
import { SuspendedAppeal } from "@/components/auth/SuspendedAppeal";
import { useRegistrationStatus } from "@/hooks/useRegistrationStatus";

/**
 * `/auth/x/callback` when X refused the sign-in because the account is
 * suspended (backend code `x_account_suspended`).
 *
 * Instead of a "Back to sign in" dead end that only loops them through X
 * again, the Google and email sign-up options sit right here.
 *
 * Exactly one sign-in link: `RegisterForm` carries its own, so ours renders
 * only when registration is off. While its status loads, a fixed-height
 * placeholder holds the form's place so the screen doesn't jump.
 *
 * `nextPath` / `source` are the `?next` / `?ref` of the page the X sign-in
 * started from, carried across the redirect (`stashXSignInContext`).
 */
interface XSuspendedSignupProps {
  nextPath?: string | null;
  source?: string | null;
}

export function XSuspendedSignup({
  nextPath = null,
  source = null,
}: XSuspendedSignupProps) {
  const intl = useIntl();
  const { isRegistrationEnabled, isLoading } = useRegistrationStatus();
  const closed = !isLoading && isRegistrationEnabled === false;

  return (
    <Card data-testid="x-login-status" data-state="x_suspended">
      <CardHeader>
        <CardTitle className="text-xl font-semibold">
          {intl.formatMessage({ id: "auth.x_suspended.title", defaultMessage: "X won't let this account sign in" })}
        </CardTitle>
        <CardDescription>
          {closed
            ? intl.formatMessage({ id: "auth.x_suspended.body_closed", defaultMessage: "This X account is suspended, so X won't share it with Postory." })
            : intl.formatMessage({
                id: "auth.x_suspended.body",
                defaultMessage:
                  "This X account is suspended, so X won't share it with Postory. You can still create a Postory account with Google or email.",
              })}
        </CardDescription>
        <SuspendedAppeal />
      </CardHeader>
      <CardContent className="space-y-6">
        {isLoading ? (
          <div
            aria-hidden
            data-testid="x-suspended-form-placeholder"
            className="h-[30rem] bg-panel"
          />
        ) : !closed ? (
          <RegisterForm
            hideXSignup
            nextOverride={nextPath}
            refOverride={source}
          />
        ) : (
          <p className="pa-links">
            {intl.formatMessage({ id: "auth.x_suspended.have_account", defaultMessage: "Already have a Postory account?" })}{" "}
            <Link href="/login">
              {intl.formatMessage({ id: "auth.login.sign_in", defaultMessage: "Sign in" })}
            </Link>
          </p>
        )}
      </CardContent>
    </Card>
  );
}
