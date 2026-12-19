"use client";

import { useState } from "react";
import { useIntl } from "react-intl";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import Link from "next/link";

import { Button } from "@/components/ui/button";
import { FormInput } from "@/components/auth/FormInput";
import {
  forgotPasswordSchema,
  type ForgotPasswordFormData,
} from "@/lib/validations/auth";
import { forgotPassword } from "@/services/auth";
import { authErrorMessage } from "@/components/auth/authErrorMessage";
import analytics from "@/lib/analytics";

export function ForgotPasswordForm() {
  const intl = useIntl();
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [isSuccess, setIsSuccess] = useState(false);

  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<ForgotPasswordFormData>({
    resolver: zodResolver(forgotPasswordSchema),
  });

  const onSubmit = async (data: ForgotPasswordFormData) => {
    setIsLoading(true);
    setError(null);

    try {
      await forgotPassword({ email: data.email });
      analytics.capture("password_reset_requested");
      setIsSuccess(true);
    } catch (err) {
      setError(
        authErrorMessage(
          intl,
          err,
          intl.formatMessage({ id: "auth.unexpected_error", defaultMessage: "An unexpected error occurred. Please try again." }),
        ),
      );
    } finally {
      setIsLoading(false);
    }
  };

  // Show success message after request
  if (isSuccess) {
    return (
      <div data-testid="forgot-sent" className="space-y-6">
        <div className="rounded-2xl border border-line2 border-l-2 border-l-run bg-panel p-4">
          <h3 className="text-xs text-run-text">
            {intl.formatMessage({ id: "auth.forgot.sent_title", defaultMessage: "Check your email" })}
          </h3>
          <p className="mt-3 text-sm leading-6 text-dim">
            {intl.formatMessage({
              id: "auth.forgot.sent_body",
              defaultMessage: "If an account exists with that email address, we've sent instructions to reset your password. If you don't see it, check your Spam or Junk folder.",
            })}
          </p>
        </div>
        <p className="pa-links">
          {intl.formatMessage({ id: "auth.forgot.remember", defaultMessage: "Remember your password?" })}{" "}
          <Link
            href="/login"
          >
            {intl.formatMessage({ id: "auth.login.sign_in", defaultMessage: "Sign in" })}
          </Link>
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {/* noValidate: zod is the one validation authority (as on RegisterForm).
          Without it the browser's native type="email" check blocks submit with
          its own bubble and our inline message never shows. */}
      <form onSubmit={handleSubmit(onSubmit)} noValidate className="space-y-4">
        <FormInput
          label={intl.formatMessage({ id: "auth.field.email", defaultMessage: "Email" })}
          type="email"
          placeholder={intl.formatMessage({ id: "auth.field.email_placeholder", defaultMessage: "you@example.com" })}
          autoComplete="email"
          error={errors.email}
          {...register("email")}
        />

        {error && (
          <div
            data-testid="forgot-error"
            role="alert"
            className="rounded-xl border border-destructive/40 bg-destructive/[0.06] p-3 text-sm text-block-text"
          >
            {error}
          </div>
        )}

        <Button type="submit" variant="accent" className="h-12 w-full hover:bg-ink hover:text-background" disabled={isLoading}>
          {isLoading
            ? intl.formatMessage({ id: "auth.forgot.sending", defaultMessage: "Sending..." })
            : intl.formatMessage({ id: "auth.forgot.submit", defaultMessage: "Send reset link" })}
        </Button>
      </form>

      <p className="pa-links">
        {intl.formatMessage({ id: "auth.forgot.remember", defaultMessage: "Remember your password?" })}{" "}
        <Link
          href="/login"
        >
          {intl.formatMessage({ id: "auth.login.sign_in", defaultMessage: "Sign in" })}
        </Link>
      </p>
    </div>
  );
}
