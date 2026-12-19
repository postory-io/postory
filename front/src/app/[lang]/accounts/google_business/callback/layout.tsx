import type { Metadata } from "next";
import "@/app/app-utilities.css";

// Outside the (protected) group, like every connect callback: its own noindex.
export const metadata: Metadata = { robots: { index: false, follow: true } };

export default function GoogleBusinessCallbackLayout({ children }: { children: React.ReactNode }) {
  return children;
}
