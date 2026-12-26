import type { Metadata } from "next";

import { AppText } from "@/components/i18n/AppText";
import { homeMedia } from "@/components/landing/home/homeMedia";
import { AppDocumentTitle } from "@/components/layout/AppDocumentTitle";
import { SetupPostersProvider } from "@/components/onboarding/setupPosters";
import { bandMedia, bandPosters } from "@/components/start/band/bandMedia";

import { SettingsLayoutClient } from "./SettingsLayoutClient";
import "@/app/app-utilities.css";

export { generateStaticParams } from "@/lib/i18n/buildEnglishOnly";

export const metadata: Metadata = {
  // The translated tab title comes from <AppDocumentTitle>, whose en string repeats this one.
  title: "AI social media manager",
};

export default function SettingsLayout({ children }: { children: React.ReactNode }) {
  return (
    <AppText>
      <SetupPostersProvider posters={bandPosters(bandMedia((name) => homeMedia(name)))}>
        <SettingsLayoutClient>
          <AppDocumentTitle />
          {children}
        </SettingsLayoutClient>
      </SetupPostersProvider>
    </AppText>
  );
}
