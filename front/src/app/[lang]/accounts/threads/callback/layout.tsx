import type { Metadata } from "next";
import "@/app/app-utilities.css";

// The page is a client component and cannot export `metadata` itself. This
// callback sits OUTSIDE the (protected) group — it is a child of the top-level
// `accounts/` directory, not of `(protected)/accounts` — so it inherits neither
// that group's noindex nor any robots.txt Disallow. Declared here so a raw fetch
// of the OAuth landing URL is not an invitation to index it.
// Scoped to this directory on purpose: a layout at the `accounts/` segment would
// also wrap the route-group's own /accounts page.
export const metadata: Metadata = {
  robots: { index: false, follow: true },
};

export default function ThreadsCallbackLayout({ children }: { children: React.ReactNode }) {
  return children;
}
