import { Suspense } from "react";
import type { Metadata } from "next";
import { serverIntl } from "@/lib/i18n/serverIntl";
import { McpApprovalLoading, McpApprovalScreen } from "./McpApprovalScreen";

export async function generateMetadata(): Promise<Metadata> {
  const intl = await serverIntl();
  return {
    title: intl.formatMessage({ id: "mcp.approval.tab_title", defaultMessage: "Review AI app delivery" }),
    robots: { index: false, follow: false },
    referrer: "no-referrer",
  };
}

export default function McpApprovePage() {
  return <Suspense fallback={<McpApprovalLoading />}><McpApprovalScreen /></Suspense>;
}
