import type { Metadata } from "next";

import { AppText } from "@/components/i18n/AppText";
import { homeMedia } from "@/components/landing/home/homeMedia";
import { SetupPostersProvider } from "@/components/onboarding/setupPosters";
import { bandMedia, bandPosters } from "@/components/start/band/bandMedia";

import { ProtectedLayoutClient } from "./ProtectedLayoutClient";
import "@/app/app-utilities.css";

export { generateStaticParams } from "@/lib/i18n/buildEnglishOnly";

export const metadata: Metadata = {
  // The translated tab title comes from <AppDocumentTitle> in ProtectedLayoutClient, whose en string repeats this one.
  title: "AI social media manager",
  // The whole signed-in surface. A signed-out fetch serves this shell with a 200
  // and the root layout's `index, follow` (plus its googleBot directive); only a
  // JS-executing crawler follows the client redirect to /login and sees its
  // noindex. Declared here so a raw, non-rendering fetch gets the same answer.
  // `follow: true` keeps link equity flowing from /security, /data-deletion and
  // /privacy-policy, which link to /accounts on purpose.
  robots: { index: false, follow: true },
};

export default function ProtectedLayout({ children }: { children: React.ReactNode }) {
  // The header's Setup popover shows its next step with the band's poster.
  return (
    <AppText>
      <SetupPostersProvider posters={bandPosters(bandMedia((name) => homeMedia(name)))}>
        <ProtectedLayoutClient>{children}</ProtectedLayoutClient>
      </SetupPostersProvider>
    </AppText>
  );
}
