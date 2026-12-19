import { homeMedia } from "@/components/landing/home/homeMedia";
import { PUBLIC_SITE } from "@/edition/publicRoots";

import { AuthLayoutClient } from "./AuthLayoutClient";

export { generateStaticParams } from "@/lib/i18n/buildEnglishOnly";

export default function AuthLayout({ children }: { children: React.ReactNode }) {
  // An own server's showcase plays the landing's agent loop, read here (fs, its `?v=` version).
  return <AuthLayoutClient loop={PUBLIC_SITE ? undefined : homeMedia("agent")}>{children}</AuthLayoutClient>;
}
