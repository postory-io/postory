"use client";

import { useEffect, useState } from "react";
import { useForm, type FieldErrors } from "react-hook-form";
import analytics from "@/lib/analytics";
import { zodResolver } from "@hookform/resolvers/zod";
import Link from "next/link";
import { useIntl } from "react-intl";
import { useSearchParams } from "next/navigation";

import { Button } from "@/components/ui/button";
import { FormInput } from "@/components/auth/FormInput";
import { PasswordRequirements } from "@/components/auth/PasswordRequirements";
import { GoogleAuthButton } from "@/components/auth/GoogleAuthButton";
import { XAuthButton } from "@/components/auth/XAuthButton";
import { GOOGLE_SIGN_IN, X_SIGN_IN } from "@/edition/signIn";
import { AuthLegalNote } from "@/components/auth/AuthLegalNote";
import { AddAccountBanner } from "@/components/auth/AddAccountBanner";
import { InAppSignInNote, useInAppSignIn } from "@/components/auth/InAppSignInNote";
import { registerSubmitLabel } from "@/components/auth/registerPitch";
import { registerSchema, type RegisterFormData } from "@/lib/validations/auth";
import { register as registerUser, resendVerification } from "@/services/auth";
import { ApiError, markFullPageNavigation } from "@/services/api";
import { accountCapText, authErrorMessage } from "@/components/auth/authErrorMessage";
import {
  AddAccountCapError,
  useAddAccountMode,
} from "@/hooks/useAddAccountMode";
import { useAuth } from "@/hooks/useAuth";
import { safeNextPath, useSafeNextPath } from "@/hooks/useSafeNextPath";
import { setPendingAuthNext } from "@/lib/pendingAuthNext";
import { captureVerificationResendFailed } from "@/lib/authFailureTelemetry";
import { readVisitorId } from "@/lib/ab/cookie";
import { trackSignupClientRejected, trackSignupServerRejected } from "@/lib/signupRejection";
import { suggestEmail } from "@/lib/emailTypo";
import { peekPromoCode } from "@/lib/promoCode";
import type { TokenResponse } from "@/types/auth";

// Registration and resend share a 60-second mail cooldown on the server.
const VERIFICATION_COOLDOWN_SECONDS = 60;

function nameFromEmail(email: string): string {
  const local = email.split("@")[0] || "";
  // Replace dots, underscores, hyphens with spaces and capitalize words
  return local
    .replace(/[._-]+/g, " ")
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

interface RegisterFormProps {
  /** Leave out "Continue with X" — for a page X itself just refused (a
   *  suspended account on `/auth/x/callback`), where only Google and email
   *  can still create the account. */
  hideXSignup?: boolean;
  /** The visitor's code gives a plan free: the button offers no trial. */
  withoutTrial?: boolean;
  /** What the button says instead: the page tests its words. */
  submitLabel?: string;
  /** The first account of an own server: it takes the setup code, and Google and X cannot make it. */
  needsOwnerCode?: boolean;
  /** `?next` / `?ref` for a page whose URL lost them (the X callback carries
   *  them across the redirect in sessionStorage). The URL wins where present. */
  nextOverride?: string | null;
  refOverride?: string | null;
  /** The email form's account was created: the page swaps its sales headline
   *  for the success state (the card below says where the link went). */
  onRegistered?: () => void;
  /** The person went back from that state to correct the address. */
  onEditEmail?: () => void;
}

export function RegisterForm({
  hideXSignup = false,
  withoutTrial = false,
  submitLabel,
  needsOwnerCode = false,
  nextOverride = null,
  refOverride = null,
  onRegistered,
  onEditEmail,
}: RegisterFormProps = {}) {
  const intl = useIntl();
  const inApp = useInAppSignIn("register");
  const { login } = useAuth();
  const {
    isAddAccountMode,
    snapshot,
    finalize,
    captureGoogleSnapshot,
    finalizeGoogle,
  } = useAddAccountMode();
  const searchParams = useSearchParams();
  const nextPath = useSafeNextPath() ?? safeNextPath(nextOverride);
  const source = searchParams.get("ref") ?? refOverride;
  const [isLoading, setIsLoading] = useState(false);
  // The busy label belongs to the email form only; X/Google launches just disable it.
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Register refused a taken email (its code): the error offers sign-in.
  // Asked for even where the server's status could not be read.
  const [isCodeRefused, setIsCodeRefused] = useState(false);
  const asksOwnerCode = needsOwnerCode || isCodeRefused;
  const [emailTaken, setEmailTaken] = useState(false);
  const [successEmail, setSuccessEmail] = useState<string | null>(null);

  const [resendAt, setResendAt] = useState(0);
  const [secondsLeft, setSecondsLeft] = useState(0);
  const [resent, setResent] = useState(false);
  // Only once the field is left: mid-typing, "name@gmail.co" is not a typo yet.
  const [emailLeft, setEmailLeft] = useState(false);

  function startResendCooldown() {
    setSecondsLeft(VERIFICATION_COOLDOWN_SECONDS);
    setResendAt(Date.now() + VERIFICATION_COOLDOWN_SECONDS * 1000);
  }

  useEffect(() => {
    if (!resendAt) return;
    const timer = window.setInterval(() => {
      const remaining = Math.max(0, Math.ceil((resendAt - Date.now()) / 1000));
      setSecondsLeft(remaining);
      if (remaining === 0) window.clearInterval(timer);
    }, 1000);
    return () => window.clearInterval(timer);
  }, [resendAt]);

  async function resend(email: string) {
    setIsLoading(true);
    setError(null);
    setResent(false);
    try {
      await resendVerification(email);
      setResent(true);
      startResendCooldown();
    } catch (err) {
      captureVerificationResendFailed(err, "register");
      setError(authErrorMessage(intl, err, intl.formatMessage({
        id: "auth.verify.resend_failed",
        defaultMessage: "Failed to resend verification email. Please try again.",
      })));
    } finally {
      setIsLoading(false);
    }
  }

  const {
    register,
    handleSubmit,
    watch,
    getValues,
    setValue,
    formState: { errors },
  } = useForm<RegisterFormData>({
    resolver: zodResolver(registerSchema),
  });

  const onSubmit = async (data: RegisterFormData) => {
    setIsLoading(true);
    setIsSubmitting(true);
    setError(null);
    setEmailTaken(false);
    const snap = snapshot();

    try {
      setPendingAuthNext(nextPath);
      const user = await registerUser({
        email: data.email,
        name: nameFromEmail(data.email),
        password: data.password,
        source: source ?? undefined,
        next: nextPath ?? undefined,
        // Links this signup back to whichever variants this browser was shown.
        visitor_id: readVisitorId() ?? undefined,
        // Read at submit time — usePromoCode on the page has already captured
        // ?promote= into storage by now. Persisted server-side so the code
        // survives verifying the email in another tab or device.
        promo_code: peekPromoCode() ?? undefined,
        owner_code: data.owner_code || undefined,
      });
      // Open already (the server sends no letters, or it is its owner's account):
      // sign in now instead of waiting on a letter that never comes.
      if (user.is_email_verified) {
        const response = await login(data.email, data.password);
        await finalize(snap); // throws AddAccountCapError if over cap
        goToApp(Boolean(response.requires_welcome));
        return;
      }
      startResendCooldown();
      setSuccessEmail(data.email);
      onRegistered?.();
    } catch (err) {
      if (err instanceof AddAccountCapError) {
        setError(accountCapText(intl));
        return;
      }
      trackSignupServerRejected(err, hideXSignup);
      if (err instanceof ApiError && err.code === "owner_code_refused") setIsCodeRefused(true);
      setEmailTaken(err instanceof ApiError && err.code === "email_taken");
      setError(
        authErrorMessage(
          intl,
          err,
          intl.formatMessage({ id: "auth.unexpected_error", defaultMessage: "An unexpected error occurred. Please try again." }),
        ),
      );
    } finally {
      setIsLoading(false);
      setIsSubmitting(false);
    }
  };

  const trackEmailFix = (via: "typo_hint" | "change_link") => {
    try {
      // How only — never the address or any part of it.
      analytics.capture("signup_email_fix", { via });
    } catch {
      // Tracking must never break the form.
    }
  };

  // Back to the form with what was typed: the wrong address never gets its
  // letter, so the right one has to make the account.
  const changeEmail = () => {
    trackEmailFix("change_link");
    setSuccessEmail(null);
    setResent(false);
    setError(null);
    onEditEmail?.();
  };

  const onInvalid = (invalid: FieldErrors<RegisterFormData>) => {
    trackSignupClientRejected(Object.keys(invalid), getValues(), hideXSignup);
  };

  // Flag the navigation so fetches Safari kills mid-redirect (e.g. the
  // usage-gate probe fired by the auth-state flip) aren't reported as errors.
  // Feature funnels pass ?next=/… so signup lands on the feature, not /app.
  const goToApp = (requiresWelcome = false) => {
    markFullPageNavigation();
    // replace, not assign: the auth page must not stay in history under the
    // app, or Back re-enters it and the (auth) layout bounces the user forward.
    window.location.replace(requiresWelcome ? "/welcome" : (nextPath ?? "/app"));
  };

  // Capture snapshot before the Google OAuth popup opens.
  const onGoogleStart = () => {
    setError(null);
    setEmailTaken(false);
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

  // Carry the addAccount flag (or the funnel destination) through to /login.
  const loginQuery = new URLSearchParams();
  if (nextPath) loginQuery.set("next", nextPath);
  if (source) loginQuery.set("ref", source);
  const loginHref = isAddAccountMode
    ? "/login?addAccount=1"
    : loginQuery.size
      ? `/login?${loginQuery.toString()}`
      : "/login";

  // Show success message after registration (email verification flow)
  if (successEmail) {
    return (
      <div data-testid="register-success" className="space-y-6">
        <div className="rounded-2xl border border-line2 border-l-2 border-l-run bg-panel p-4">
          <h3 className="flex items-center gap-2.5 text-xs text-run-text">
            <span aria-hidden className="size-2 shrink-0 rounded-full bg-run" />
            {intl.formatMessage({ id: "auth.register.success_title", defaultMessage: "Registration successful!" })}
          </h3>
          <p className="mt-3 text-sm leading-6 text-dim">
            {intl.formatMessage(
              {
                id: "auth.register.success_body",
                defaultMessage:
                  "Check {email} for your verification link. It may take a few minutes. If it hasn’t arrived, check your spam folder or request a new link.",
              },
              { email: <strong className="[overflow-wrap:anywhere]">{successEmail}</strong> },
            )}
          </p>
          <Button
            type="button"
            variant="outline"
            className="mt-4"
            disabled={isLoading || secondsLeft > 0}
            onClick={() => resend(successEmail)}
          >
            {secondsLeft > 0
              ? intl.formatMessage({ id: "auth.register.resend_in", defaultMessage: "Resend in {seconds}s" }, { seconds: secondsLeft })
              : intl.formatMessage({ id: "auth.verify.resend", defaultMessage: "Resend verification email" })}
          </Button>
          <p className="mt-3 text-sm text-dim">
            {intl.formatMessage({ id: "auth.register.wrong_address", defaultMessage: "Wrong address?" })}{" "}
            <button type="button" className="font-medium text-ink underline underline-offset-2" onClick={changeEmail}>
              {intl.formatMessage({ id: "auth.register.change_email", defaultMessage: "Change it" })}
            </button>
          </p>
          {resent && <p role="status" className="mt-3 text-sm text-dim">
            {intl.formatMessage({ id: "auth.register.resend_received", defaultMessage: "Request received. Check your inbox for a new link if your account still needs verification." })}
          </p>}
          {error && <p role="alert" className="mt-3 text-sm text-block-text">{error}</p>}
          {isAddAccountMode && (
            <p className="mt-3 text-xs text-faint">
              {intl.formatMessage({ id: "auth.register.success_add_account", defaultMessage: "Once verified, the new account will be added to your switcher. You can keep using your current account in the meantime." })}
            </p>
          )}
        </div>
        <p className="pa-links">
          {intl.formatMessage({ id: "auth.register.already_verified", defaultMessage: "Already verified?" })}{" "}
          <Link href={loginHref}>
            {intl.formatMessage({ id: "auth.login.sign_in", defaultMessage: "Sign in" })}
          </Link>
        </p>
      </div>
    );
  }

  const providers = !asksOwnerCode && (GOOGLE_SIGN_IN || X_SIGN_IN);
  const suggestion = emailLeft ? suggestEmail(watch("email") || "") : null;
  const emailField = register("email");

  return (
    <div className="space-y-6">
      {isAddAccountMode && <AddAccountBanner />}
      <InAppSignInNote surface="register" signIn={inApp} />

      {providers && <><div className="space-y-3">
        {!hideXSignup && X_SIGN_IN && (
          <XAuthButton
            mode="signup"
            onHold={() => inApp.hold("X")}
            disabled={isLoading}
            onStart={() => {
              setError(null);
              setEmailTaken(false);
              setIsLoading(true);
            }}
            // X's page never came (its app took it) or the start failed:
            // Google and email come back.
            onAttemptEnd={() => setIsLoading(false)}
          />
        )}
        {GOOGLE_SIGN_IN && <GoogleAuthButton
          onHold={() => inApp.hold("Google")}
          onStart={onGoogleStart}
          onSuccess={handleGoogleSuccess}
          onError={handleGoogleError}
          disabled={isLoading}
          next={nextPath}
          source={source}
        />}
        <AuthLegalNote />
      </div>

      <div className="pa-or">
        {intl.formatMessage({ id: "auth.or_use_email", defaultMessage: "Or use email" })}
      </div></>}

      {/* noValidate: zod is the one validation authority. Without it the
          browser's type="email" check blocks a malformed email before
          handleSubmit runs: no inline message, no signup_form_rejected. */}
      <form onSubmit={handleSubmit(onSubmit, onInvalid)} noValidate className="space-y-4">
        <FormInput
          label={intl.formatMessage({ id: "auth.field.email", defaultMessage: "Email" })}
          type="email"
          placeholder={intl.formatMessage({ id: "auth.field.email_placeholder", defaultMessage: "you@example.com" })}
          autoComplete="email"
          error={errors.email}
          {...emailField}
          onFocus={() => setEmailLeft(false)}
          onBlur={(event) => {
            void emailField.onBlur(event);
            setEmailLeft(true);
          }}
        />
        {suggestion && (
          <p data-testid="email-suggestion" className="-mt-2 text-sm text-dim">
            {intl.formatMessage(
              { id: "auth.register.email_suggestion", defaultMessage: "Did you mean <fix>{email}</fix>?" },
              {
                email: suggestion,
                fix: (chunks) => (
                  <button
                    type="button"
                    className="font-medium text-ink underline underline-offset-2 [overflow-wrap:anywhere]"
                    onClick={() => {
                      trackEmailFix("typo_hint");
                      setValue("email", suggestion, { shouldValidate: true });
                    }}
                  >
                    {chunks}
                  </button>
                ),
              },
            )}
          </p>
        )}

        <FormInput
          label={intl.formatMessage({ id: "auth.field.password", defaultMessage: "Password" })}
          type="password"
          placeholder={intl.formatMessage({ id: "auth.register.password_placeholder", defaultMessage: "Create a password" })}
          autoComplete="new-password"
          error={errors.password}
          {...register("password")}
        />
        <PasswordRequirements password={watch("password") || ""} />

        {asksOwnerCode && (
          <div className="space-y-2">
            <FormInput
              label={intl.formatMessage({ id: "auth.register.owner_code", defaultMessage: "Setup code" })}
              type="text"
              autoComplete="off"
              spellCheck={false}
              {...register("owner_code")}
            />
            <p className="text-xs leading-5 text-faint">
              {intl.formatMessage(
                {
                  id: "auth.register.owner_code_hint",
                  defaultMessage: "It is {name} in the .env file on your server. This first account becomes the admin.",
                },
                { name: "OWNER_CODE" },
              )}
            </p>
          </div>
        )}

        {error && (
          <div
            data-testid="register-error"
            role="alert"
            className="rounded-xl border border-destructive/40 bg-destructive/[0.06] p-3 text-sm text-block-text"
          >
            {emailTaken
              ? intl.formatMessage(
                  {
                    id: "auth.register.email_taken_sign_in",
                    defaultMessage: "Email already registered. <link>Sign in instead</link>",
                  },
                  {
                    link: (chunks) => (
                      <Link href={loginHref} className="font-medium underline underline-offset-2">
                        {chunks}
                      </Link>
                    ),
                  },
                )
              : error}
          </div>
        )}

        <Button type="submit" variant="accent" className="h-12 w-full hover:bg-ink hover:text-background" disabled={isLoading}>
          {isSubmitting
            ? intl.formatMessage({ id: "auth.register.creating", defaultMessage: "Creating account..." })
            : (submitLabel ?? registerSubmitLabel(withoutTrial, intl))}
        </Button>
      </form>

      <p className="pa-links">
        {intl.formatMessage({ id: "auth.register.have_account", defaultMessage: "Already have an account?" })}{" "}
        <Link href={loginHref}>
          {intl.formatMessage({ id: "auth.login.sign_in", defaultMessage: "Sign in" })}
        </Link>
      </p>
    </div>
  );
}
