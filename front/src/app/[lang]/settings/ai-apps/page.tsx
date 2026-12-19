import { Suspense } from "react";
import type { Metadata } from "next";
import { homeMedia } from "@/components/landing/home/homeMedia";
import { McpPage } from "@/components/mcp/McpPage";

export const metadata: Metadata = {
  robots: { index: false, follow: true },
};

/**
 * Settings → MCP (was /ai-apps, which now redirects here).
 * Consent (/ai-apps/connect) and delivery approval (/ai-apps/approve) keep
 * their own focused layouts and URLs. The empty state's Claude loop is read
 * here: `homeMedia` is server-only and versions each URL (`?v=`).
 */
export default function McpSettingsPage() {
  return <Suspense><McpPage introLoop={homeMedia("claude")} /></Suspense>;
}
