import type { Metadata } from "next";
import "@/app/app-utilities.css";

export const metadata: Metadata = { robots: { index: false, follow: true } };

export default function SnapchatCallbackLayout({ children }: { children: React.ReactNode }) {
  return children;
}
