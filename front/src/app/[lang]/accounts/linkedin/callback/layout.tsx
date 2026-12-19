import type { Metadata } from "next";
import "@/app/app-utilities.css";

// The page is a client component and cannot export `metadata` itself. This
// callback sits OUTSIDE the (protected) group, as X's, Threads' and Bluesky's
// do, so it inherits neither that group's noindex nor any robots.txt Disallow.
// Declared here so a raw fetch of the OAuth landing URL is not an invitation to
// index it. /accounts/linkedin/callback is the redirect URI
// registered with LinkedIn: the path never moves.
export const metadata: Metadata = {
  robots: { index: false, follow: true },
};

export default function LinkedInCallbackLayout({ children }: { children: React.ReactNode }) {
  return children;
}
