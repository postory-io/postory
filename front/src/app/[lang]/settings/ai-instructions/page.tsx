"use client";

import { FormattedMessage } from "react-intl";
import { SettingsSection } from "@/components/settings/SettingsSection";
import { AIInstructionsSettings } from "@/components/settings/AIInstructionsSettings";

export default function SettingsPage() {
  return (
    <SettingsSection title={<FormattedMessage id="settings.tabs.ai_instructions" defaultMessage="AI Instructions" />}>
      <AIInstructionsSettings />
    </SettingsSection>
  );
}
