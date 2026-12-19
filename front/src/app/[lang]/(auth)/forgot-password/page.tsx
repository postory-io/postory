import type { Metadata } from "next";
import { ForgotPasswordCard } from "@/components/auth/ForgotPasswordCard";

export const metadata: Metadata = {
  title: "Forgot Password",
  description: "Reset your Postory account password. Enter your email to receive a secure password reset link and regain access to your account.",
  // The (auth) group layout is a client component, so the group has no single
  // place for this — every auth route declares it at its own level, as /login
  // and /register already do.
  robots: { index: false, follow: true },
};

export default function ForgotPasswordPage() {
  return <ForgotPasswordCard />;
}
