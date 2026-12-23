"use client";

import { useState } from "react";
import { useIntl } from "react-intl";

import { AuthPanel } from "@/components/auth/AuthPanel";
import { ForgotPasswordForm } from "@/components/auth/ForgotPasswordForm";

export function ForgotPasswordCard() {
  const intl = useIntl();
  const [sent, setSent] = useState(false);
  if (sent) {
    return (
      <AuthPanel title={intl.formatMessage({ id: "auth.forgot.sent_title", defaultMessage: "Check your email" })}>
        <ForgotPasswordForm sent onSent={() => setSent(true)} />
      </AuthPanel>
    );
  }
  return (
    <AuthPanel
      title={intl.formatMessage({ id: "auth.forgot.title", defaultMessage: "Forgot password?" })}
      description={intl.formatMessage({ id: "auth.forgot.subtitle", defaultMessage: "Enter your email and we'll send you a reset link" })}
    >
      <ForgotPasswordForm sent={false} onSent={() => setSent(true)} />
    </AuthPanel>
  );
}
