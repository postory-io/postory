"use client";

import { Suspense, useState } from "react";
import { useIntl } from "react-intl";
import Link from "next/link";

import {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardContent,
} from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { ResetPasswordForm } from "@/components/auth/ResetPasswordForm";
import { useAuth } from "@/hooks/useAuth";
import { useUrlCredential } from "@/hooks/useUrlCredential";

function ResetPasswordContent() {
  const intl = useIntl();
  // Reads the fragment first, falls back to `?token=` for links already sent,
  // and scrubs it from the address bar either way.
  const token = useUrlCredential("token");
  const [done, setDone] = useState(false);
  const { refreshUser } = useAuth();
  // The reset ended every session of its account. Ask again at once, so a browser that was signed in as it says
  // so now: left stale, "Sign in" opened the app for a moment, every call refused, before landing on /login.
  const onDone = () => {
    setDone(true);
    void refreshUser();
  };

  // `undefined` means the client effect has not run yet — showing the invalid-link
  // card here would flash an error at someone holding a working link.
  if (token === undefined) {
    return <LoadingCard />;
  }

  // Show error state if no token in URL
  if (!token) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="text-2xl text-center">
            {intl.formatMessage({ id: "auth.reset.invalid_title", defaultMessage: "Invalid link" })}
          </CardTitle>
          <CardDescription className="text-center">
            {intl.formatMessage({ id: "auth.reset.invalid_subtitle", defaultMessage: "This password reset link is invalid or has expired" })}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div data-testid="reset-invalid-link" className="space-y-6 text-center">
            <div className="rounded-2xl border border-destructive/40 bg-destructive/[0.06] p-4">
              <p className="text-sm text-block-text">
                {intl.formatMessage({
                  id: "auth.reset.missing_token",
                  defaultMessage: "The reset link you used is missing a token. Please request a new password reset link.",
                })}
              </p>
            </div>
            <Link href="/forgot-password" className="inline-block w-full">
              <Button variant="accent" className="h-12 w-full hover:bg-ink hover:text-background">
                {intl.formatMessage({ id: "auth.reset.request_new", defaultMessage: "Request new link" })}
              </Button>
            </Link>
          </div>
        </CardContent>
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-2xl text-center">
          {done
            ? intl.formatMessage({ id: "auth.reset.success_title", defaultMessage: "Password reset successful!" })
            : intl.formatMessage({ id: "auth.reset.title", defaultMessage: "Reset password" })}
        </CardTitle>
        {!done && (
          <CardDescription className="text-center">
            {intl.formatMessage({ id: "auth.reset.subtitle", defaultMessage: "Enter your new password below" })}
          </CardDescription>
        )}
      </CardHeader>
      <CardContent>
        <ResetPasswordForm token={token} done={done} onDone={onDone} />
      </CardContent>
    </Card>
  );
}

function LoadingCard() {
  const intl = useIntl();
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-2xl text-center">
          {intl.formatMessage({ id: "auth.reset.title", defaultMessage: "Reset password" })}
        </CardTitle>
        <CardDescription className="text-center">
          {intl.formatMessage({ id: "auth.loading", defaultMessage: "Loading..." })}
        </CardDescription>
      </CardHeader>
      <CardContent>
        <div className="flex justify-center py-8">
          <div className="size-7 animate-spin rounded-full border-2 border-spot-text border-t-transparent" />
        </div>
      </CardContent>
    </Card>
  );
}

export default function ResetPasswordPage() {
  return (
    <Suspense fallback={<LoadingCard />}>
      <ResetPasswordContent />
    </Suspense>
  );
}
