import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Verify Email",
  description: "Verify your email address to finish creating your Postory account.",
  // This URL carries a single-use verification token in its query string — worse
  // to invite into an index than an empty shell. The (auth) group layout is a
  // client component, so it is declared here.
  robots: { index: false, follow: true },
};

export default function VerifyEmailLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return children;
}
