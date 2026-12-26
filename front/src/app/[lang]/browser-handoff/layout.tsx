import type { Metadata } from "next";
import { AppText } from "@/components/i18n/AppText";
import { serverIntl } from "@/lib/i18n/serverIntl";
import "@/app/app-utilities.css";

export { generateStaticParams } from "@/lib/i18n/buildEnglishOnly";

export async function generateMetadata(): Promise<Metadata> {
  const intl = await serverIntl();
  return {
    title: intl.formatMessage({ id: "browser_handoff.tab_title", defaultMessage: "Open Postory in Your Browser" }),
    robots: { index: false, follow: false },
  };
}

export default function BrowserHandoffLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return <AppText>{children}</AppText>;
}
