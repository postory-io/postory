"use client";

import { redirect, useSearchParams } from "next/navigation";
import { FormattedMessage } from "react-intl";
import dynamic from "next/dynamic";

import { SettingsSection } from "@/components/settings/SettingsSection";
import { GeneralSettings } from "@/components/settings/GeneralSettings";
import { NotificationsSettings } from "@/components/settings/NotificationsSettings";
import { legacySettingsHref } from "@/components/settings/settingsRoutes";
import { useAuth } from "@/hooks/useAuth";

const LocalAiSettings = dynamic(() => import("@/components/settings/LocalAiSettings").then((m) => m.LocalAiSettings));

export default function GeneralSettingsPage() {
  const params = useSearchParams();
  const { user } = useAuth();
  const legacy = legacySettingsHref(new URLSearchParams(params.toString()));
  if (legacy && !legacy.startsWith("/settings/general")) {
    redirect(legacy);
    return null;
  }
  return (
    <SettingsSection
      title={<FormattedMessage id="settings.tabs.general" defaultMessage="General" />}
      description={<FormattedMessage id="settings.description" defaultMessage="Your profile and notifications." />}
      contentClassName="space-y-8"
    >
      {user?.local_ai_available && user.is_email_verified && <LocalAiSettings />}
      {/* Notification preferences refuse an unverified email (401): not asked until it is verified. */}
      {user?.is_email_verified === false ? null : <NotificationsSettings />}
      <GeneralSettings />
    </SettingsSection>
  );
}
