"use client";

import Link from "next/link";
import { FormattedMessage } from "react-intl";
import { BookOpen, ExternalLink } from "lucide-react";

import { SettingsSection } from "@/components/settings/SettingsSection";
import { ApiKeysPanel } from "@/components/mcp/ApiKeysPanel";
import { API_DOCS_QUICKSTART } from "@/components/mcp/apiDocsLinks";
import { Button } from "@/components/ui/button";

export default function SettingsPage() {
  return (
    <SettingsSection
      title={<FormattedMessage id="mcp.manage.api_keys" defaultMessage="API keys" />}
      actions={
        <Button asChild size="sm" variant="outline">
          <Link href={API_DOCS_QUICKSTART} target="_blank" rel="noopener noreferrer" data-testid="api-keys-docs">
            <BookOpen className="mr-1.5 size-3.5" aria-hidden="true" />
            <FormattedMessage id="mcp.connect.api_docs" defaultMessage="API docs" />
            <ExternalLink className="ml-1.5 size-3.5" aria-hidden="true" />
          </Link>
        </Button>
      }
    >
      <ApiKeysPanel />
    </SettingsSection>
  );
}
