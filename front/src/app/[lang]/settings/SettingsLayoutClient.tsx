"use client";

import { usePathname } from "@/lib/i18n/usePathname";

import { AppShell } from "@/components/layout/AppShell";
import { SettingsWorkspace } from "@/components/settings/SettingsWorkspace";
import { useVerificationHold } from "@/hooks/useVerificationHold";

interface SettingsLayoutClientProps {
  children: React.ReactNode;
}

/** General (profile, account deletion) is the one section an unverified email may open. */
function isGeneralSection(pathname: string | null): boolean {
  return pathname === "/settings/general" || pathname?.startsWith("/settings/general/") === true;
}

/**
 * `/settings`: no banned gate — a restricted account is
 * sent to /login here, as before (pinned in `layoutGuards.integration.test.tsx`).
 * Every section but General reads only what refuses an unverified email, so an
 * unverified user is held and sent to /app, as the (protected) pages are.
 */
export function SettingsLayoutClient({ children }: SettingsLayoutClientProps) {
  const pathname = usePathname();
  const heldForVerification = useVerificationHold(!isGeneralSection(pathname));
  return (
    <AppShell bannedGate={false}>
      <SettingsWorkspace>{heldForVerification ? null : children}</SettingsWorkspace>
    </AppShell>
  );
}
