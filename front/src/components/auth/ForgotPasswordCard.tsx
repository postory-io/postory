"use client";

import { useIntl } from "react-intl";

import { AuthPanel } from "@/components/auth/AuthPanel";
import { ForgotPasswordForm } from "@/components/auth/ForgotPasswordForm";

export function ForgotPasswordCard() {
  const intl = useIntl();
  return (
    <AuthPanel
      title={intl.formatMessage({ id: "auth.forgot.title", defaultMessage: "Forgot password?" })}
      description={intl.formatMessage({ id: "auth.forgot.subtitle", defaultMessage: "Enter your email and we'll send you a reset link" })}
    >
      <ForgotPasswordForm />
    </AuthPanel>
  );
}
