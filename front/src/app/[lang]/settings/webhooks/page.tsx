"use client";

import { FormattedMessage } from "react-intl";
import { SettingsSection } from "@/components/settings/SettingsSection";
import { WebhooksPanel } from "@/components/mcp/WebhooksPanel";

export default function SettingsPage() {
  return (
    <SettingsSection title={<FormattedMessage id="mcp.manage.webhooks" defaultMessage="Webhooks" />}>
      <WebhooksPanel />
    </SettingsSection>
  );
}
