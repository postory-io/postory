import type { Metadata } from "next";
import "@/app/app-utilities.css";

// The page is a client component and cannot export `metadata` itself. This
// callback sits OUTSIDE the (protected) group — deliberately, see the page's own
// header comment about the 127.0.0.1 → localhost origin hop — so it inherits
// neither that group's noindex nor any robots.txt Disallow. Declared here so a
// raw fetch of the OAuth landing URL is not an invitation to index it.
// Scoped to this directory on purpose: a layout at the `accounts/` segment would
// also wrap the route-group's own /accounts page.
export const metadata: Metadata = {
  robots: { index: false, follow: true },
};

export default function BlueskyCallbackLayout({ children }: { children: React.ReactNode }) {
  return children;
}
