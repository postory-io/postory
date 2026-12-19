"use client";

import { Check, X } from "lucide-react";
import { useIntl } from "react-intl";
import { PASSWORD_REQUIREMENTS } from "@/lib/validations/auth";
import { passwordRequirementMessage } from "@/lib/validations/authMessages";
import { cn } from "@/lib/utils";

interface PasswordRequirementsProps {
  password: string;
}

export function PasswordRequirements({ password }: PasswordRequirementsProps) {
  const intl = useIntl();
  return (
    <ul className="mt-1 space-y-1">
      {PASSWORD_REQUIREMENTS.map((req) => {
        const met = password.length > 0 && req.test(password);
        const attempted = password.length > 0;
        return (
          <li key={req.key} className="flex min-w-0 items-center gap-1.5 text-xs leading-4">
            {met ? (
              <Check className="size-3.5 shrink-0 text-run-text" />
            ) : (
              <X
                className={cn(
                  "size-3.5 shrink-0",
                  attempted ? "text-block-text" : "text-faint",
                )}
              />
            )}
            <span
              className={cn(
                met
                  ? "text-ink"
                  : attempted
                    ? "text-block-text"
                    : "text-faint",
              )}
            >
              {intl.formatMessage(passwordRequirementMessage(req.key))}
            </span>
          </li>
        );
      })}
    </ul>
  );
}
