import type { IntlShape, MessageDescriptor } from "react-intl";

import type { PASSWORD_REQUIREMENTS } from "@/lib/validations/auth";

/**
 * The zod schemas in `auth.ts` carry these catalogue ids as their messages; the
 * form shows them through here. An id with an entry is translated, anything
 * else (a server `detail`) is shown as it came.
 */
const VALIDATION: MessageDescriptor[] = [
  {
    id: "auth.validation.invalid_email",
    defaultMessage: "Invalid email address",
  },
  {
    id: "auth.validation.password_required",
    defaultMessage: "Password is required",
  },
  {
    id: "auth.validation.password_requirements",
    defaultMessage: "Password does not meet all requirements",
  },
  {
    id: "auth.validation.email_domain_blocked",
    defaultMessage: "Registration with this email domain is not allowed",
  },
  {
    id: "auth.validation.confirm_password",
    defaultMessage: "Please confirm your password",
  },
  {
    id: "auth.validation.passwords_mismatch",
    defaultMessage: "Passwords do not match",
  },
  {
    id: "auth.validation.current_password_required",
    defaultMessage: "Current password is required",
  },
  {
    id: "auth.validation.name_required",
    defaultMessage: "Name is required",
  },
  {
    id: "auth.validation.name_too_long",
    defaultMessage: "Name is too long",
  },
];

const VALIDATION_BY_ID = new Map(VALIDATION.map((descriptor) => [descriptor.id, descriptor]));

export function validationMessage(intl: IntlShape, message: string | undefined): string {
  if (!message) return "";
  const descriptor = VALIDATION_BY_ID.get(message);
  return descriptor ? intl.formatMessage(descriptor) : message;
}

const REQUIREMENT: Record<(typeof PASSWORD_REQUIREMENTS)[number]["key"], MessageDescriptor> = {
  minLength: { id: "auth.password_req.min_length", defaultMessage: "At least 8 characters" },
  uppercase: {
    id: "auth.password_req.uppercase",
    defaultMessage: "At least 1 uppercase letter",
  },
  lowercase: {
    id: "auth.password_req.lowercase",
    defaultMessage: "At least 1 lowercase letter",
  },
  digit: { id: "auth.password_req.digit", defaultMessage: "At least 1 digit" },
  special: {
    id: "auth.password_req.special",
    defaultMessage: "At least 1 special character",
  },
};

export function passwordRequirementMessage(
  key: (typeof PASSWORD_REQUIREMENTS)[number]["key"],
): MessageDescriptor {
  return REQUIREMENT[key];
}
