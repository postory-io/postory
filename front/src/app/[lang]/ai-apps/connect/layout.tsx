import type { ReactNode } from "react";
import type { Metadata } from "next";
import { serverIntl } from "@/lib/i18n/serverIntl";

// The page is a client component, so its metadata lives here. Without it the
// consent screen showed the home page's <title> and was indexable.
export async function generateMetadata(): Promise<Metadata> {
  const intl = await serverIntl();
  return {
    title: { absolute: intl.formatMessage({ id: "mcp.consent.tab_title", defaultMessage: "Connect an AI app | Postory" }) },
    robots: { index: false, follow: false },
    referrer: "no-referrer",
  };
}

export default function McpConnectLayout({ children }: { children: ReactNode }) {
  return children;
}
