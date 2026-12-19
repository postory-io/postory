"use client";

import { useEffect, useState } from "react";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import Link from "next/link";
import { useIntl } from "react-intl";
import { useRouter, useSearchParams } from "next/navigation";

import { Button } from "@/components/ui/button";
import { FormInput } from "@/components/auth/FormInput";
import { GoogleAuthButton } from "@/components/auth/GoogleAuthButton";
import { XAuthButton } from "@/components/auth/XAuthButton";
import { InAppSignInNote, useInAppSignIn } from "@/components/auth/InAppSignInNote";
import { GOOGLE_SIGN_IN, X_SIGN_IN } from "@/edition/signIn";
import { PUBLIC_SITE } from "@/edition/publicRoots";
import { AuthLegalNote } from "@/components/auth/AuthLegalNote";
import { AddAccountBanner } from "@/components/auth/AddAccountBanner";
import { XConnectedElsewhereBanner } from "@/components/auth/XConnectedElsewhereBanner";
import { readConnectedElsewhere } from "@/lib/signInHint";
import { loginSchema, type LoginFormData } from "@/lib/validations/auth";
import { Tooltip, TooltipTrigger, TooltipContent } from "@/components/ui/tooltip";
import { useAuth } from "@/hooks/useAuth";
import { useRegistrationStatus } from "@/hooks/useRegistrationStatus";
import { markFullPageNavigation } from "@/services/api";
import { isEmailNotVerified } from "@/services/apiError";
import { resendVerification } from "@/services/auth";
import {
  AddAccountCapError,
  useAddAccountMode,
} from "@/hooks/useAddAccountMode";
import { useSafeNextPath } from "@/hooks/useSafeNextPath";
import type { TokenResponse } from "@/types/auth";
import { accountCapText, authErrorMessage } from "@/components/auth/authErrorMessage";
import {
  captureLoginRejected,
  captureVerificationResendFailed,
} from "@/lib/authFailureTelemetry";

export function LoginForm() {
  const intl = useIntl();
  const inApp = useInAppSignIn("login");
  const { login } = useAuth();
  const {
    isAddAccountMode,
    snapshot,
    finalize,
    captureGoogleSnapshot,
    finalizeGoogle,
  } = useAddAccountMode();
  const { isRegistrationEnabled, needsOwnerCode } = useRegistrationStatus();
  const router = useRouter();
  // A server nobody owns yet has no account to sign in to.
  useEffect(() => {
    if (needsOwnerCode) router.replace("/register");
  }, [needsOwnerCode, router]);
  const searchParams = useSearchParams();
  const nextPath = useSafeNextPath();
  // X sign-in refused: the X account is another Postory account's connection.
  const connectedElsewhere = readConnectedElsewhere(searchParams);
  const ownerMethod = connectedElsewhere?.hint?.method;
  const [isLoading, setIsLoading] = useState(false);
  // The busy label belongs to the email form only; X/Google launches just disable it.
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // The address a sign-in was just refused for as unverified, and what became
  // of the new link asked for it: the field itself may be edited meanwhile.
  const [unverifiedEmail, setUnverifiedEmail] = useState("");
  const [resend, setResend] = useState<"idle" | "sending" | "sent">("idle");
  const [resendError, setResendError] = useState<string | null>(null);

  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<LoginFormData>({
    resolver: zodResolver(loginSchema),
  });

  // Full reload when entering /app — guarantees a clean rebuild of in-app
  // state (sidebar sessions, drafts, queries) for the new identity. Safari
  // kills fetches still in flight from the auth-state flip (the app-wide
  // usage-gate probe), so flag the navigation first to keep those benign
  // aborts out of error tracking.
  const goToApp = (requiresWelcome = false) => {
    markFullPageNavigation();
    // replace, not assign: the auth page must not stay in history under the
    // app, or Back re-enters it and the (auth) layout bounces the user forward.
    window.location.replace(requiresWelcome ? "/welcome" : (nextPath ?? "/app"));
  };

  const onSubmit = async (data: LoginFormData) => {
    setIsLoading(true);
    setIsSubmitting(true);
    setError(null);
    const snap = snapshot();

    try {
      const response = await login(data.email, data.password, nextPath);
      await finalize(snap); // throws AddAccountCapError if over cap
      goToApp(Boolean(response.requires_welcome));
    } catch (err) {
      // Shown on the form only: without this a refused sign-in reaches no one.
      captureLoginRejected(err);
      if (err instanceof AddAccountCapError) {
        setError(accountCapText(intl));
      } else if (isEmailNotVerified(err)) {
        setError("email_not_verified");
        setUnverifiedEmail(data.email);
        setResend("idle");
        setResendError(null);
      } else {
        setError(
          authErrorMessage(
            intl,
            err,
            intl.formatMessage({ id: "auth.unexpected_error", defaultMessage: "An unexpected error occurred. Please try again." }),
            { credentials: true },
          ),
        );
      }
      setIsLoading(false);
      setIsSubmitting(false);
    }
  };

  // The first link may be lost or a day old, and this is the only page the
  // person comes back to: without it the notice is a dead end.
  const resendLink = async () => {
    setResend("sending");
    setResendError(null);
    try {
      await resendVerification(unverifiedEmail);
      setResend("sent");
    } catch (err) {
      captureVerificationResendFailed(err, "login");
      setResend("idle");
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
    }
  };

  // Capture a snapshot the moment the user clicks the Google button — by the
  // time onSuccess fires, AuthContext has already mutated stored accounts.
  const onGoogleStart = () => {
    setError(null);
    setIsLoading(true);
    captureGoogleSnapshot();
  };

  const handleGoogleSuccess = async (response: TokenResponse) => {
    try {
      await finalizeGoogle();
      goToApp(Boolean(response.requires_welcome));
    } catch (err) {
      if (err instanceof AddAccountCapError) {
        setError(accountCapText(intl));
        setIsLoading(false);
      } else {
        throw err;
      }
    }
  };

  const handleGoogleError = (errorMessage: string) => {
    setError(errorMessage);
    setIsLoading(false);
  };

  // Carry the addAccount flag through to /register so the user can add by
  // creating a new account too.
  const registerQuery = new URLSearchParams();
  if (nextPath) registerQuery.set("next", nextPath);
  const source = searchParams.get("ref");
  if (source) registerQuery.set("ref", source);
  const registerHref = isAddAccountMode
    ? "/register?addAccount=1"
    : registerQuery.size
      ? `/register?${registerQuery.toString()}`
      : "/register";

  return (
    <div className="space-y-6">
      {isAddAccountMode && <AddAccountBanner />}
      {connectedElsewhere && (
        <XConnectedElsewhereBanner hint={connectedElsewhere.hint} />
      )}
      <InAppSignInNote surface="login" signIn={inApp} />

      {(GOOGLE_SIGN_IN || X_SIGN_IN) && <><div className="flex flex-col gap-3">
        {X_SIGN_IN && <XAuthButton
          mode="login"
          onHold={() => inApp.hold("X")}
          disabled={isLoading}
          onStart={() => {
            setError(null);
            setIsLoading(true);
          }}
          // X's page never came (its app took it) or the start failed:
          // Google and email come back.
          onAttemptEnd={() => setIsLoading(false)}
        />}
        {/* The owner signs in with Google: that button goes first. */}
        {GOOGLE_SIGN_IN && <div className={ownerMethod === "google" ? "-order-1" : undefined}>
          <GoogleAuthButton
            onHold={() => inApp.hold("Google")}
            onStart={onGoogleStart}
            onSuccess={handleGoogleSuccess}
            onError={handleGoogleError}
            disabled={isLoading}
            next={nextPath}
            source={source}
          />
        </div>}
        <AuthLegalNote />
      </div>

      <div className="pa-or">
        {intl.formatMessage({ id: "auth.or_use_email", defaultMessage: "Or use email" })}
      </div></>}

      {/* noValidate: zod is the one validation authority (as on RegisterForm).
          Without it the browser's native type="email" check blocks submit with
          its own bubble and our inline message never shows. */}
      <form onSubmit={handleSubmit(onSubmit)} noValidate className="space-y-4">
        <FormInput
          label={intl.formatMessage({ id: "auth.field.email", defaultMessage: "Email" })}
          type="email"
          placeholder={intl.formatMessage({ id: "auth.field.email_placeholder", defaultMessage: "you@example.com" })}
          autoComplete="email"
          autoFocus={ownerMethod === "email"}
          error={errors.email}
          {...register("email")}
        />

        <FormInput
          label={intl.formatMessage({ id: "auth.field.password", defaultMessage: "Password" })}
          type="password"
          placeholder={
            intl.formatMessage({ id: "auth.login.password_placeholder", defaultMessage: "Enter your password" })
          }
          autoComplete="current-password"
          error={errors.password}
          {...register("password")}
        />

        {error && error !== "email_not_verified" && (
          <div
            data-testid="login-error"
            role="alert"
            className="rounded-xl border border-destructive/40 bg-destructive/[0.06] p-3 text-sm text-block-text"
          >
            {error}
          </div>
        )}

        {error === "email_not_verified" && (
          <div
            data-testid="login-unverified"
            className="rounded-xl border border-wait/50 bg-wait/[0.07] p-3 text-sm"
          >
            <p className="text-xs text-wait-text">
              {intl.formatMessage({ id: "auth.login.unverified_title", defaultMessage: "Email not verified" })}
            </p>
            <p className="mt-1 text-muted-foreground">
              {intl.formatMessage({ id: "auth.login.unverified_body", defaultMessage: "Please check your inbox (and spam folder) for a verification link. You can also sign in with Google to verify your account automatically." })}
            </p>
            {resend === "sent" ? (
              <p role="status" className="mt-3 text-muted-foreground">
                {intl.formatMessage({ id: "auth.register.resend_received", defaultMessage: "Request received. Check your inbox for a new link if your account still needs verification." })}
              </p>
            ) : (
              <Button
                type="button"
                variant="outline"
                className="mt-3"
                disabled={isLoading || resend === "sending"}
                onClick={resendLink}
              >
                {resend === "sending"
                  ? intl.formatMessage({ id: "auth.forgot.sending", defaultMessage: "Sending..." })
                  : intl.formatMessage({ id: "auth.verify.resend", defaultMessage: "Resend verification email" })}
              </Button>
            )}
            {resendError && (
              <p role="alert" className="mt-3 text-block-text">
                {resendError}
              </p>
            )}
          </div>
        )}

        <Button type="submit" variant="accent" className="h-12 w-full hover:bg-ink hover:text-background" disabled={isLoading}>
          {isSubmitting
            ? isAddAccountMode
              ? intl.formatMessage({ id: "auth.login.adding_account", defaultMessage: "Adding account..." })
              : intl.formatMessage({ id: "auth.login.signing_in", defaultMessage: "Signing in..." })
            : isAddAccountMode
              ? intl.formatMessage({ id: "auth.login.add_account", defaultMessage: "Add this account" })
              : intl.formatMessage({ id: "auth.login.sign_in", defaultMessage: "Sign in" })}
        </Button>
      </form>

      <div className="pa-links space-y-2">
        <div>
          <Link href="/forgot-password">
            {intl.formatMessage({ id: "auth.login.forgot_password", defaultMessage: "Forgot your password?" })}
          </Link>
        </div>
        {(isRegistrationEnabled || PUBLIC_SITE) && <p>
          {intl.formatMessage({ id: "auth.login.no_account", defaultMessage: "Don't have an account?" })}{" "}
          {isRegistrationEnabled ? (
            <Link href={registerHref}>
              {intl.formatMessage({ id: "auth.login.sign_up", defaultMessage: "Sign up" })}
            </Link>
          ) : (
            <Tooltip>
              <TooltipTrigger asChild>
                <span className="cursor-default text-faint2">
                  {intl.formatMessage({ id: "auth.login.sign_up", defaultMessage: "Sign up" })}
                </span>
              </TooltipTrigger>
              <TooltipContent>
                {intl.formatMessage({ id: "auth.login.sign_up_soon", defaultMessage: "Available soon" })}
              </TooltipContent>
            </Tooltip>
          )}
        </p>}
      </div>
    </div>
  );
}
