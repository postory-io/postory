"use client";

import Link from "next/link";
import { useIntl } from "react-intl";
import { ExternalLink } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

import { GUIDES_URL, SITE_URL } from "@/edition/site";
import { API_DOCS_QUICKSTART } from "@/components/mcp/apiDocsLinks";
import { McpCopySnippet } from "./McpCopySnippet";

/** The first call with a key, against the origin the MCP server URL names
 *  (the same backend serves `/mcp` and `/api/v1`). The key stays an
 *  environment variable, as in the API docs. */
export function firstCall(serverUrl: string): string {
  return `curl ${apiOrigin(serverUrl)}/api/v1/me \\\n  -H "Authorization: Bearer $POSTORY_API_KEY"`;
}

/** The origin the MCP server URL names, which serves `/api/v1` too; a missing or odd URL keeps this site's. */
function apiOrigin(serverUrl: string): string {
  try {
    return new URL(serverUrl).origin;
  } catch {
    return SITE_URL;
  }
}

/**
 * API keys → how a key is used: the first HTTP call, the MCP server URL a
 * key also works at (n8n, scripts), and the reference. The tab shows no
 * separate Server URL card: this is the one place a key flow needs it.
 */
/** The n8n integration page: the Postory node, its install and templates. Without one, the card names the node's Base URL. */
const N8N_PAGE = GUIDES_URL === null ? null : `${GUIDES_URL}/integrations/n8n`;

export function ApiKeyUsageCard({ serverUrl }: { serverUrl: string }) {
  const intl = useIntl();
  return (
    <Card data-testid="api-key-usage">
      <CardHeader>
        <CardTitle className="text-base">{intl.formatMessage({ id: "mcp.keys.usage_title", defaultMessage: "Use a key" })}</CardTitle>
        <CardDescription>
          {intl.formatMessage({
            id: "mcp.keys.usage_intro",
            defaultMessage: "Send it as a Bearer token to the HTTP API, or to the server URL from n8n and scripts.",
          })}
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <McpCopySnippet label={intl.formatMessage({ id: "mcp.connect.terminal", defaultMessage: "Terminal" })} body={firstCall(serverUrl)} />
        {serverUrl && (
          <McpCopySnippet
            label={intl.formatMessage({ id: "mcp.manage.server_url", defaultMessage: "Server URL" })}
            body={serverUrl}
            testId="api-key-usage-server-url"
          />
        )}
        {!N8N_PAGE && (
          <McpCopySnippet
            label={intl.formatMessage({ id: "mcp.keys.n8n_base_url", defaultMessage: "Base URL for the Postory node in n8n" })}
            body={apiOrigin(serverUrl)}
            testId="api-key-usage-n8n-base-url"
          />
        )}
        <div className="flex flex-wrap gap-x-5 gap-y-1">
          <Button asChild variant="link" className="h-auto p-0">
            <Link href={API_DOCS_QUICKSTART} target="_blank" rel="noopener noreferrer">
              {intl.formatMessage({ id: "mcp.connect.api_docs", defaultMessage: "API docs" })}
              <ExternalLink className="ml-1.5 size-3.5" aria-hidden="true" />
            </Link>
          </Button>
          {N8N_PAGE && <Button asChild variant="link" className="h-auto p-0">
            <Link href={N8N_PAGE} target="_blank" rel="noopener noreferrer" data-testid="api-key-usage-n8n">
              {intl.formatMessage({ id: "mcp.keys.use_with_n8n", defaultMessage: "Use with n8n" })}
              <ExternalLink className="ml-1.5 size-3.5" aria-hidden="true" />
            </Link>
          </Button>}
        </div>
      </CardContent>
    </Card>
  );
}
