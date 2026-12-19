"use client";

import { Suspense, useEffect, useRef, useState } from "react";
import { useIntl } from "react-intl";
import { useSearchParams } from "next/navigation";
import Link from "next/link";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";

import {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardContent,
} from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { FormInput } from "@/components/auth/FormInput";
import {
  forgotPasswordSchema,
  type ForgotPasswordFormData,
} from "@/lib/validations/auth";
import { verifyEmail, resendVerification } from "@/services/auth";
import { ApiError, markFullPageNavigation } from "@/services/api";
import { safeNextPath } from "@/hooks/useSafeNextPath";
import { consumePendingAuthNext } from "@/lib/pendingAuthNext";
import { captureVerificationResendFailed } from "@/lib/authFailureTelemetry";
import { useUrlCredential } from "@/hooks/useUrlCredential";
import { useAuth } from "@/hooks/useAuth";
import { needsSignupWelcome } from "@/lib/signupWelcome";
import {
  authErrorMessage,
  isInvalidTokenError,
} from "@/components/auth/authErrorMessage";

type VerificationStatus = "loading" | "success" | "error" | "no-token";

function VerifyEmailContent() {
  const intl = useIntl();
  const searchParams = useSearchParams();
  const { user, isAuthenticated, isLoading: authLoading } = useAuth();
  // The verification token moved to the fragment so it stops appearing in nginx,
  // Cloudflare and product analytics URLs; `?token=` is still honoured because
  // older messages may still be in inboxes. `next` is
  // a destination path, not a credential, so it stays a normal query param.
  const token = useUrlCredential("token");
  const nextPath = safeNextPath(searchParams.get("next"));

  const [result, setResult] = useState<{
    token: string;
    status: VerificationStatus;
    message: string;
    linkSpent?: boolean;
    /** The account works unconfirmed: only its own session confirms it, and no new link is asked for here. */
    signInToConfirm?: boolean;
  } | null>(null);
  const status = token === null ? "no-token" : result && result.token === token ? result.status : "loading";
  const [isResending, setIsResending] = useState(false);
  const [resendSuccess, setResendSuccess] = useState(false);
  const [resendError, setResendError] = useState<string | null>(null);

  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<ForgotPasswordFormData>({
    resolver: zodResolver(forgotPasswordSchema),
  });

  // Auto-verify email on mount if token exists (ref guard prevents double call in StrictMode)
  const verifiedRef = useRef<string | null>(null);
  const verifyingRef = useRef(false);
  const linkInvalid = intl.formatMessage({
    id: "auth.verify.link_invalid",
    defaultMessage: "The verification link is invalid or has expired.",
  });
  useEffect(() => {
    if (!token || verifiedRef.current === token || verifyingRef.current) return;
    verifiedRef.current = token;
    verifyingRef.current = true;

    const verify = async () => {
      try {
        const response = await verifyEmail(token);
        // Prefer the destination carried by the email (works across devices),
        // then the browser-stashed fallback for older verification messages.
        // Both are re-validated here, not just where they were written: the
        // stashed one comes back out of localStorage, which anything running on
        // this origin can write to.
        //
        // Arm the flag first, like every other hard navigation in the app
        // (LoginForm, RegisterForm, AuthContext.logout/switchAccount,
        // TopUpBalanceDialog). Leaving the document is not a failure, so any
        // request this page has in flight must not be reported as one — this
        // was the last `window.location` call site that did not say so.
        // replace, not a pushed href: the spent verification link must not be
        // a Back target under /welcome or the app.
        markFullPageNavigation();
        window.location.replace(
          response.requires_welcome
            ? "/welcome"
            : nextPath ?? safeNextPath(consumePendingAuthNext()) ?? "/app",
        );
      } catch (err) {
        verifyingRef.current = false;
        setResult({
          token,
          status: "error",
          linkSpent: isInvalidTokenError(err),
          signInToConfirm: err instanceof ApiError && err.code === "sign_in_to_confirm",
          message: authErrorMessage(
            intl,
            err,
            intl.formatMessage({
              id: "auth.verify.unexpected_error",
              defaultMessage: "An unexpected error occurred during verification.",
            }),
            { invalidToken: linkInvalid },
          ),
        });
      }
    };

    verify();
  }, [intl, linkInvalid, nextPath, token, result]);

  // A link opened a second time (another tab, the mail app's browser, a double
  // click) is already spent. Someone signed in whose address is verified has
  // nothing left to do here: send them on instead of showing a failure. Only
  // in the error branch — the layout keeps /verify-email open to signed-in
  // users on purpose, so a fresh link still verifies.
  // A link that confirms only where its own account is signed in (`sign_in_to_confirm`) says so to anyone else.
  const verifiedViewer = !authLoading && user?.is_email_verified === true && !result?.signInToConfirm;
  useEffect(() => {
    if (status !== "error" || !verifiedViewer) return;
    markFullPageNavigation();
    window.location.replace(
      needsSignupWelcome(user) ? "/welcome" : nextPath ?? "/app",
    );
  }, [status, verifiedViewer, user, nextPath]);

  const onResendSubmit = async (data: ForgotPasswordFormData) => {
    setIsResending(true);
    setResendError(null);
    setResendSuccess(false);

    try {
      await resendVerification(data.email);
      setResendSuccess(true);
    } catch (err) {
      captureVerificationResendFailed(err, "verify_email");
      setResendError(
        authErrorMessage(
          intl,
          err,
          intl.formatMessage({
            id: "auth.verify.resend_failed",
            defaultMessage: "Failed to resend verification email. Please try again.",
          }),
        ),
      );
    } finally {
      setIsResending(false);
    }
  };

  // Loading state while verifying — and, after a refusal, until auth has
  // loaded and decided whether this viewer is sent on (no failure flash).
  if (status === "loading" || (status === "error" && (authLoading || verifiedViewer))) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="text-2xl text-center">
            {intl.formatMessage({ id: "auth.verify.verifying_title", defaultMessage: "Verifying email" })}
          </CardTitle>
          <CardDescription className="text-center">
            {intl.formatMessage({ id: "auth.verify.verifying_subtitle", defaultMessage: "Please wait while we verify your email address..." })}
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

  // Success state
  if (status === "success") {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="text-2xl text-center">
            {intl.formatMessage({ id: "auth.verify.success_title", defaultMessage: "Email verified!" })}
          </CardTitle>
          <CardDescription className="text-center">
            {intl.formatMessage({ id: "auth.verify.success_subtitle", defaultMessage: "Your email has been successfully verified" })}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="space-y-6 text-center">
            <div className="rounded-2xl border border-run/40 bg-run/[0.06] p-4">
              <h3 className="text-xs text-run-text">
                {intl.formatMessage({ id: "auth.verify.success_heading", defaultMessage: "Verification successful" })}
              </h3>
              <p className="mt-3 text-sm leading-6 text-dim">
                {intl.formatMessage({ id: "auth.verify.success_body", defaultMessage: "Your email address has been verified. You can now access all features of the application." })}
              </p>
            </div>
            <Link href="/login" className="inline-block w-full">
              <Button variant="accent" className="h-12 w-full hover:bg-ink hover:text-background">{intl.formatMessage({ id: "auth.login.sign_in", defaultMessage: "Sign in" })}</Button>
            </Link>
          </div>
        </CardContent>
      </Card>
    );
  }

  // Error state (invalid or expired token). A spent link is most often one
  // that already verified this address, so a signed-out visitor is offered
  // Sign in first; the resend form stays below it.
  if (status === "error") {
    const linkSpent = result?.linkSpent === true;
    const offerSignIn = !isAuthenticated;
    return (
      <Card>
        <CardHeader>
          <CardTitle className="text-2xl text-center">
            {linkSpent
              ? intl.formatMessage({ id: "auth.verify.link_spent_title", defaultMessage: "This link was already used or has expired" })
              : intl.formatMessage({ id: "auth.verify.failed_title", defaultMessage: "Verification failed" })}
          </CardTitle>
          <CardDescription className="text-center">
            {linkSpent
              ? intl.formatMessage({ id: "auth.verify.link_spent_subtitle", defaultMessage: "If your email is already verified, sign in. Otherwise, request a new link below." })
              : intl.formatMessage({ id: "auth.verify.failed_subtitle", defaultMessage: "We couldn't verify your email address" })}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div data-testid="verify-error" className="space-y-6">
            {!linkSpent && (
              <div className="rounded-2xl border border-destructive/40 bg-destructive/[0.06] p-4 text-center">
                <p className="text-sm text-block-text">
                  {result?.message || linkInvalid}
                </p>
              </div>
            )}

            {offerSignIn && (
              <Link href="/login" className="inline-block w-full">
                <Button variant="accent" className="h-12 w-full hover:bg-ink hover:text-background">
                  {intl.formatMessage({ id: "auth.login.sign_in", defaultMessage: "Sign in" })}
                </Button>
              </Link>
            )}

            {!result?.signInToConfirm && <div className="border-t border-line2 pt-6">
              <h4 className="mb-4 text-[11px] text-faint">
                {intl.formatMessage({ id: "auth.verify.request_new", defaultMessage: "Request a new verification email" })}
              </h4>
              {/* noValidate: zod is the one validation authority. */}
              <form
                onSubmit={handleSubmit(onResendSubmit)}
                noValidate
                className="space-y-4"
              >
                <FormInput
                  label={intl.formatMessage({ id: "auth.field.email", defaultMessage: "Email" })}
                  type="email"
                  placeholder={intl.formatMessage({ id: "auth.field.email_placeholder", defaultMessage: "you@example.com" })}
                  autoComplete="email"
                  error={errors.email}
                  {...register("email")}
                />

                {resendError && (
                  <div className="rounded-xl border border-destructive/40 bg-destructive/[0.06] p-3 text-sm text-block-text">
                    {resendError}
                  </div>
                )}

                {resendSuccess && (
                  <div className="rounded-xl border border-run/40 bg-run/[0.06] p-3 text-sm text-dim">
                    {intl.formatMessage({ id: "auth.verify.sent", defaultMessage: "Verification email sent! Please check your inbox." })}
                  </div>
                )}

                <Button
                  type="submit"
                  variant={offerSignIn ? "outline" : "accent"}
                  className={offerSignIn ? "h-12 w-full" : "h-12 w-full hover:bg-ink hover:text-background"}
                  disabled={isResending}
                >
                  {isResending
                    ? intl.formatMessage({ id: "auth.forgot.sending", defaultMessage: "Sending..." })
                    : intl.formatMessage({ id: "auth.verify.resend", defaultMessage: "Resend verification email" })}
                </Button>
              </form>
            </div>}

            {!offerSignIn && (
              <p className="pa-links">
                {intl.formatMessage({ id: "auth.register.already_verified", defaultMessage: "Already verified?" })}{" "}
                <Link href="/login">
                  {intl.formatMessage({ id: "auth.login.sign_in", defaultMessage: "Sign in" })}
                </Link>
              </p>
            )}
          </div>
        </CardContent>
      </Card>
    );
  }

  // No token state
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-2xl text-center">
          {intl.formatMessage({ id: "auth.verify.no_token_title", defaultMessage: "Verify your email" })}
        </CardTitle>
        <CardDescription className="text-center">
          {intl.formatMessage({ id: "auth.verify.no_token_subtitle", defaultMessage: "Enter your email to receive a new verification link" })}
        </CardDescription>
      </CardHeader>
      <CardContent>
        <div className="space-y-6">
          <div data-testid="verify-no-token" className="rounded-2xl border border-line2 bg-panel p-4">
            <p className="text-sm text-muted-foreground">
              {intl.formatMessage({ id: "auth.verify.no_token_body", defaultMessage: "No verification token found in the URL. If you need to verify your email, please enter your email address below to receive a new verification link." })}
            </p>
          </div>

          {/* noValidate: zod is the one validation authority. */}
          <form onSubmit={handleSubmit(onResendSubmit)} noValidate className="space-y-4">
            <FormInput
              label={intl.formatMessage({ id: "auth.field.email", defaultMessage: "Email" })}
              type="email"
              placeholder={intl.formatMessage({ id: "auth.field.email_placeholder", defaultMessage: "you@example.com" })}
              autoComplete="email"
              error={errors.email}
              {...register("email")}
            />

            {resendError && (
              <div className="rounded-xl border border-destructive/40 bg-destructive/[0.06] p-3 text-sm text-block-text">
                {resendError}
              </div>
            )}

            {resendSuccess && (
              <div className="rounded-xl border border-run/40 bg-run/[0.06] p-3 text-sm text-dim">
                {intl.formatMessage({ id: "auth.verify.sent", defaultMessage: "Verification email sent! Please check your inbox." })}
              </div>
            )}

            <Button type="submit" variant="accent" className="h-12 w-full hover:bg-ink hover:text-background" disabled={isResending}>
              {isResending
                ? intl.formatMessage({ id: "auth.forgot.sending", defaultMessage: "Sending..." })
                : intl.formatMessage({ id: "auth.verify.send", defaultMessage: "Send verification email" })}
            </Button>
          </form>

          <p className="pa-links">
            {intl.formatMessage({ id: "auth.register.already_verified", defaultMessage: "Already verified?" })}{" "}
            <Link
              href="/login"
            >
              {intl.formatMessage({ id: "auth.login.sign_in", defaultMessage: "Sign in" })}
            </Link>
          </p>
        </div>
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
          {intl.formatMessage({ id: "auth.verify.loading_title", defaultMessage: "Verify email" })}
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

export default function VerifyEmailPage() {
  return (
    <Suspense fallback={<LoadingCard />}>
      <VerifyEmailContent />
    </Suspense>
  );
}
