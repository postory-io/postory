import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Reset Password",
  description: "Set a new password for your Postory account. Choose a strong password to keep your social media posts and connected accounts secure.",
  // This URL carries a single-use reset token in its query string — worse to
  // invite into an index than an empty shell. The (auth) group layout is a
  // client component, so it is declared here.
  robots: { index: false, follow: true },
};

export default function ResetPasswordLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return children;
}
