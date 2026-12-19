"use client";

import { useState, type FormEvent } from "react";
import { Loader2 } from "lucide-react";
import { useIntl } from "react-intl";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  ResponsiveModal,
  ResponsiveModalContent,
  ResponsiveModalDescription,
  ResponsiveModalHeader,
  ResponsiveModalTitle,
} from "@/components/ui/responsive-modal";
import { useAuth } from "@/hooks/useAuth";
import { failedActionText } from "@/lib/apiErrorText";
import { changeUnverifiedEmail } from "@/services/xAuth";

/** The typed-address X sign-up's way out of a typo: another address, and the link goes there. */
export function ChangeEmailDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const intl = useIntl();
  const { refreshUser } = useAuth();
  const [email, setEmail] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const address = email.trim();
    if (!address || saving) return;
    setSaving(true);
    setError(null);
    try {
      await changeUnverifiedEmail(address);
    } catch (err) {
      setError(
        failedActionText(
          err,
          intl,
          intl.formatMessage({
            id: "start.band.verify.change.failed",
            defaultMessage: "Couldn’t change the email. Please try again.",
          }),
        ),
      );
      setSaving(false);
      return;
    }
    toast.success(
      intl.formatMessage(
        { id: "start.band.verify.change.sent", defaultMessage: "Link sent to {email}" },
        { email: address },
      ),
    );
    setSaving(false);
    setEmail("");
    onOpenChange(false);
    await refreshUser();
  };

  return (
    <ResponsiveModal open={open} onOpenChange={onOpenChange} variant="dialog">
      <ResponsiveModalContent data-testid="change-email-dialog">
        <ResponsiveModalHeader className="px-5 pt-5">
          <ResponsiveModalTitle>
            {intl.formatMessage({ id: "start.band.verify.change.title", defaultMessage: "Change your email" })}
          </ResponsiveModalTitle>
          <ResponsiveModalDescription>
            {intl.formatMessage({
              id: "start.band.verify.change.line",
              defaultMessage: "We’ll send a new link there. The old one stops working.",
            })}
          </ResponsiveModalDescription>
        </ResponsiveModalHeader>
        <form onSubmit={submit} className="flex flex-col gap-3 p-5">
          <Input
            type="email"
            required
            autoComplete="email"
            value={email}
            onChange={(event) => {
              setEmail(event.target.value);
              setError(null);
            }}
            aria-label={intl.formatMessage({ id: "start.band.verify.change.label", defaultMessage: "New email" })}
            placeholder="you@example.com"
          />
          {error && (
            <p role="alert" className="text-sm text-destructive">
              {error}
            </p>
          )}
          <Button type="submit" disabled={saving}>
            {saving && <Loader2 aria-hidden className="animate-spin" />}
            {intl.formatMessage({ id: "start.band.verify.change.submit", defaultMessage: "Send the link" })}
          </Button>
        </form>
      </ResponsiveModalContent>
    </ResponsiveModal>
  );
}
