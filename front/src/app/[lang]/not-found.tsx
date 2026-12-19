import type { Metadata } from "next";
import { NotFoundBody } from "@/components/layout/NotFoundBody";
import { NotFoundShell } from "@/components/layout/NotFoundShell";
import { siteText, siteTextIn } from "@/lib/i18n/server";

export async function generateMetadata(): Promise<Metadata> {
  // Next also renders this outside the root layout (a server action's not-found), where the page's language is unknown: English.
  const { t } = await siteText().catch(() => siteTextIn("en"));
  return { title: t("Page Not Found"), robots: { index: false, follow: true } };
}

/* NotFoundShell gives it the site chrome, or its own document when Next
   renders it outside the root layout (a server action's not-found). */
export default function NotFound() {
  return (
    <NotFoundShell>
      <NotFoundBody />
    </NotFoundShell>
  );
}
