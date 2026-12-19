import type { Metadata } from "next";
import "@/app/app-utilities.css";

// Outside the (protected) group, like every connect callback: its own noindex,
// so a raw fetch of the OAuth landing URL is not an invitation to index it.
export const metadata: Metadata = {
  robots: { index: false, follow: true },
};

export default function InstagramCallbackLayout({ children }: { children: React.ReactNode }) {
  return children;
}
