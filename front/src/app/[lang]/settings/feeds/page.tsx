"use client";

import { FormattedMessage } from "react-intl";
import { SettingsSection } from "@/components/settings/SettingsSection";
import { FeedsPanel } from "@/components/feeds/FeedsPanel";

export default function SettingsPage() {
  return (
    <SettingsSection title={<FormattedMessage id="settings.tabs.feeds" defaultMessage="Feeds" />}>
      <FeedsPanel />
    </SettingsSection>
  );
}
