import { AppText } from "@/components/i18n/AppText";

export { generateStaticParams } from "@/lib/i18n/buildEnglishOnly";

/** The networks' sign-in return pages. Its text is the app's: AppText. */
export default function AccountCallbacksLayout({ children }: { children: React.ReactNode }) {
  return <AppText>{children}</AppText>;
}
