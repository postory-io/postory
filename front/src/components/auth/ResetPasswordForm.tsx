"use client";

import { useState } from "react";
import { useIntl } from "react-intl";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import Link from "next/link";

import { Button } from "@/components/ui/button";
import { FormInput } from "@/components/auth/FormInput";
import { PasswordRequirements } from "@/components/auth/PasswordRequirements";
import {
  resetPasswordSchema,
  type ResetPasswordFormData,
} from "@/lib/validations/auth";
import { resetPassword } from "@/services/auth";
import { authErrorMessage } from "@/components/auth/authErrorMessage";

interface ResetPasswordFormProps {
  token: string;
}

export function ResetPasswordForm({ token }: ResetPasswordFormProps) {
  const intl = useIntl();
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [isSuccess, setIsSuccess] = useState(false);
  // The back refused the emailed token: the only way on is a new link.
  const [tokenInvalid, setTokenInvalid] = useState(false);

  const {
    register,
    handleSubmit,
    watch,
    formState: { errors },
  } = useForm<ResetPasswordFormData>({
    resolver: zodResolver(resetPasswordSchema),
  });

  const onSubmit = async (data: ResetPasswordFormData) => {
    setIsLoading(true);
    setError(null);
    setTokenInvalid(false);

    try {
      await resetPassword({
        token,
        password: data.password,
        password_confirm: data.password_confirm,
      });
      setIsSuccess(true);
    } catch (err) {
      const invalidToken = intl.formatMessage({
        id: "auth.reset.link_invalid",
        defaultMessage: "This password reset link is invalid or has expired. Request a new one.",
      });
      const message = authErrorMessage(
        intl,
        err,
        intl.formatMessage({ id: "auth.unexpected_error", defaultMessage: "An unexpected error occurred. Please try again." }),
        { invalidToken },
      );
      setError(message);
      setTokenInvalid(message === invalidToken);
    } finally {
      setIsLoading(false);
    }
  };

  // Show success message after password reset
  if (isSuccess) {
    return (
      <div data-testid="reset-success" className="space-y-6">
        <div className="rounded-2xl border border-line2 border-l-2 border-l-run bg-panel p-4">
          <h3 className="text-xs text-run-text">
            {intl.formatMessage({ id: "auth.reset.success_title", defaultMessage: "Password reset successful!" })}
          </h3>
          <p className="mt-3 text-sm leading-6 text-dim">
            {intl.formatMessage({
              id: "auth.reset.success_body",
              defaultMessage: "Your password has been updated. You can now sign in with your new password.",
            })}
          </p>
        </div>
        <Link
          href="/login"
          className="inline-block w-full"
        >
          <Button variant="accent" className="h-12 w-full hover:bg-ink hover:text-background">{intl.formatMessage({ id: "auth.login.sign_in", defaultMessage: "Sign in" })}</Button>
        </Link>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <form onSubmit={handleSubmit(onSubmit)} className="space-y-4">
        <FormInput
          label={intl.formatMessage({ id: "auth.reset.new_password", defaultMessage: "New Password" })}
          type="password"
          placeholder={intl.formatMessage({ id: "auth.login.password_placeholder", defaultMessage: "Enter your password" })}
          autoComplete="new-password"
          error={errors.password}
          {...register("password")}
        />
        <PasswordRequirements password={watch("password") || ""} />

        <FormInput
          label={intl.formatMessage({ id: "auth.reset.confirm_password", defaultMessage: "Confirm Password" })}
          type="password"
          placeholder={intl.formatMessage({ id: "auth.reset.confirm_placeholder", defaultMessage: "Re-enter your password" })}
          autoComplete="new-password"
          error={errors.password_confirm}
          {...register("password_confirm")}
        />

        {error && (
          <div
            data-testid="reset-error"
            role="alert"
            className="rounded-xl border border-destructive/40 bg-destructive/[0.06] p-3 text-sm text-block-text"
          >
            {error}
          </div>
        )}

        {tokenInvalid && (
          <Button asChild variant="outline" className="w-full">
            <Link href="/forgot-password" data-testid="reset-request-new">
              {intl.formatMessage({ id: "auth.reset.request_new", defaultMessage: "Request new link" })}
            </Link>
          </Button>
        )}

        <Button type="submit" variant="accent" className="h-12 w-full hover:bg-ink hover:text-background" disabled={isLoading}>
          {isLoading
            ? intl.formatMessage({ id: "auth.reset.resetting", defaultMessage: "Resetting..." })
            : intl.formatMessage({ id: "auth.reset.submit", defaultMessage: "Reset password" })}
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
