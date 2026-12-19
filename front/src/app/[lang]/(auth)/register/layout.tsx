import type { Metadata } from "next";

import { REGISTER_METADATA } from "@/components/auth/registerMetadata";

export const metadata: Metadata = REGISTER_METADATA;

export default function RegisterLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return children;
}
