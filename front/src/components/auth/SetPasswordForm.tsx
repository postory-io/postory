"use client";

import { useState } from "react";
import { useIntl } from "react-intl";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";

import { Button } from "@/components/ui/button";
import { FormInput } from "@/components/auth/FormInput";
import { PasswordRequirements } from "@/components/auth/PasswordRequirements";
import { authErrorMessage } from "@/components/auth/authErrorMessage";
import { setPasswordSchema, type SetPasswordFormData } from "@/lib/validations/auth";
import { setPassword } from "@/services/auth";

/** A first password for the signed-in account, on the auth card. */
export function SetPasswordForm({ onDone, onSkip }: { onDone: () => void; onSkip: () => void }) {
  const intl = useIntl();
  const [isSaving, setIsSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const {
    register,
    handleSubmit,
    watch,
    formState: { errors },
  } = useForm<SetPasswordFormData>({ resolver: zodResolver(setPasswordSchema) });

  const onSubmit = async (data: SetPasswordFormData) => {
    setIsSaving(true);
    setError(null);
    try {
      await setPassword(data);
      onDone();
    } catch (err) {
      setError(
        authErrorMessage(
          intl,
          err,
          intl.formatMessage({ id: "settings.general.password_set_failed", defaultMessage: "Failed to set password." }),
        ),
      );
      setIsSaving(false);
    }
  };

  return (
    <form data-testid="verify-set-password" onSubmit={handleSubmit(onSubmit)} noValidate className="space-y-4">
      <FormInput
        label={intl.formatMessage({ id: "auth.reset.new_password", defaultMessage: "New Password" })}
        type="password"
        autoComplete="new-password"
        error={errors.new_password}
        {...register("new_password")}
      />
      <PasswordRequirements password={watch("new_password") || ""} />
      <FormInput
        label={intl.formatMessage({ id: "auth.reset.confirm_password", defaultMessage: "Confirm Password" })}
        type="password"
        autoComplete="new-password"
        error={errors.new_password_confirm}
        {...register("new_password_confirm")}
      />

      {error && (
        <div role="alert" className="rounded-xl border border-destructive/40 bg-destructive/[0.06] p-3 text-sm text-block-text">
          {error}
        </div>
      )}

      <Button type="submit" variant="accent" className="h-12 w-full hover:bg-ink hover:text-background" disabled={isSaving}>
        {intl.formatMessage({ id: "settings.general.set_password_submit", defaultMessage: "Set Password" })}
      </Button>
      <Button type="button" variant="ghost" className="w-full" onClick={onSkip} disabled={isSaving}>
        {intl.formatMessage({ id: "welcome.connect.skip", defaultMessage: "Skip for now" })}
      </Button>
    </form>
  );
}
