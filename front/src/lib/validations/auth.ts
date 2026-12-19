import { z } from "zod";

import { BLOCKED_EMAIL_DOMAINS } from "@/edition/site";

export const PASSWORD_REQUIREMENTS = [
  { key: "minLength", label: "At least 8 characters", test: (pw: string) => pw.length >= 8 },
  { key: "uppercase", label: "At least 1 uppercase letter", test: (pw: string) => /[A-Z]/.test(pw) },
  { key: "lowercase", label: "At least 1 lowercase letter", test: (pw: string) => /[a-z]/.test(pw) },
  { key: "digit", label: "At least 1 digit", test: (pw: string) => /\d/.test(pw) },
  { key: "special", label: "At least 1 special character", test: (pw: string) => /[^a-zA-Z0-9]/.test(pw) },
] as const;

export const passwordSchema = z.string().min(1, "auth.validation.password_required").superRefine((val, ctx) => {
  const failed = PASSWORD_REQUIREMENTS.filter((req) => !req.test(val));
  if (failed.length > 0) {
    ctx.addIssue({
      code: z.ZodIssueCode.custom,
      message: "auth.validation.password_requirements",
    });
  }
});

export const loginSchema = z.object({
  email: z.string().email("auth.validation.invalid_email"),
  password: z.string().min(1, "auth.validation.password_required"),
});

export type LoginFormData = z.infer<typeof loginSchema>;

export function isBlockedEmailDomain(email: string): boolean {
  return BLOCKED_EMAIL_DOMAINS.includes(email.toLowerCase().split("@").pop() || "");
}

export const registerSchema = z.object({
  email: z.string().email("auth.validation.invalid_email").refine(
    (email) => !isBlockedEmailDomain(email),
    "auth.validation.email_domain_blocked"
  ),
  password: passwordSchema,
  owner_code: z.string().trim().optional(),
});

export type RegisterFormData = z.infer<typeof registerSchema>;

export const forgotPasswordSchema = z.object({
  email: z.string().email("auth.validation.invalid_email"),
});

export type ForgotPasswordFormData = z.infer<typeof forgotPasswordSchema>;

export const resetPasswordSchema = z
  .object({
    password: passwordSchema,
    password_confirm: z.string().min(1, "auth.validation.confirm_password"),
  })
  .refine((data) => data.password === data.password_confirm, {
    message: "auth.validation.passwords_mismatch",
    path: ["password_confirm"],
  });

export type ResetPasswordFormData = z.infer<typeof resetPasswordSchema>;

export const updateProfileSchema = z.object({
  // Trimmed first: a name of only spaces is no name (it drew an empty avatar circle).
  name: z.string().trim().min(1, "auth.validation.name_required").max(255, "auth.validation.name_too_long"),
});

export type UpdateProfileFormData = z.infer<typeof updateProfileSchema>;

export const changePasswordSchema = z
  .object({
    current_password: z.string().min(1, "auth.validation.current_password_required"),
    new_password: passwordSchema,
    new_password_confirm: z.string().min(1, "auth.validation.confirm_password"),
  })
  .refine((data) => data.new_password === data.new_password_confirm, {
    message: "auth.validation.passwords_mismatch",
    path: ["new_password_confirm"],
  });

export type ChangePasswordFormData = z.infer<typeof changePasswordSchema>;

export const setPasswordSchema = z
  .object({
    new_password: passwordSchema,
    new_password_confirm: z.string().min(1, "auth.validation.confirm_password"),
  })
  .refine((data) => data.new_password === data.new_password_confirm, {
    message: "auth.validation.passwords_mismatch",
    path: ["new_password_confirm"],
  });

export type SetPasswordFormData = z.infer<typeof setPasswordSchema>;
