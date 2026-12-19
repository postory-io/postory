import type { Metadata } from "next";
import { LoginCard } from "@/components/auth/LoginCard";

export const metadata: Metadata = {
  title: "Sign In to Postory",
  description:
    "Sign in to Postory to run your social media with AI: create, schedule and publish from one place.",
  alternates: { canonical: "/login" },
  robots: { index: false, follow: true },
};

export default function LoginPage() {
  return <LoginCard />;
}
