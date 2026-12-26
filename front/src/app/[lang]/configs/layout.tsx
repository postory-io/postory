import { AppText } from "@/components/i18n/AppText";
import { AppDocumentTitle } from "@/components/layout/AppDocumentTitle";
import { SettingsLayoutClient } from "../settings/SettingsLayoutClient";
import "@/app/app-utilities.css";

export { generateStaticParams } from "@/lib/i18n/buildEnglishOnly";

/** Configuration preserves Settings' authentication and account-access rules. */
export default function ConfigsLayout({ children }: { children: React.ReactNode }) {
  return (
    <AppText>
      <SettingsLayoutClient>
        <AppDocumentTitle />
        {children}
      </SettingsLayoutClient>
    </AppText>
  );
}
