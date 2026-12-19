"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useIntl } from "react-intl";
import { ExternalLink, Loader2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { MCP_SERVER_URL } from "@/components/mcp/server";
import { listGrants } from "@/services/mcp";

import { AI_APPS, AiAppSetup } from "./AiAppSetup";

/**
 * The server URL the signed-in workspace shows: the backend's own
 * (`GET /api/mcp/grants` → `server_url`, the issuer its OAuth documents
 * advertise), the one API keys shows too. The build-time `MCP_SERVER_URL` the
 * public guide renders is only the fallback when that call fails — two sources
 * let a worktree's Connect tab name another stack's backend (UX).
 * `null` while loading.
 */
function useServerUrl(): string | null {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    let active = true;
    listGrants()
      .then((answer) => active && setUrl(answer.server_url || MCP_SERVER_URL))
      .catch((error) => {
        console.error("Could not load the MCP server URL", error);
        if (active) setUrl(MCP_SERVER_URL);
      });
    return () => {
      active = false;
    };
  }, []);
  return url;
}

/**
 * AI agents → Connect an agent: the app picker and its steps (`AiAppSetup`,
 * /welcome step 2's own), every URL the backend's, then where scripts go
 * instead.
 */
export function McpConnectPanel({ client }: { client?: string | null }) {
  const initialApp = AI_APPS.find(({ id }) => id === client)?.id;
  const intl = useIntl();
  const serverUrl = useServerUrl();

  if (serverUrl === null) {
    return (
      <div className="flex justify-center py-8" data-testid="mcp-connect-loading">
        <Loader2 className="size-6 animate-spin text-muted-foreground" />
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-6" data-testid="mcp-connect-panel">
      <Card>
        <CardHeader>
          <CardTitle className="text-base">
            {intl.formatMessage({ id: "mcp.connect.pick_title", defaultMessage: "Choose your AI agent" })}
          </CardTitle>
        </CardHeader>
        <CardContent className="min-w-0">
          <AiAppSetup key={initialApp} initialApp={initialApp} appServerUrl={serverUrl} agentServerUrl={serverUrl} testIdPrefix="mcp-connect" />
        </CardContent>
      </Card>

      <Card data-testid="mcp-connect-scripts">
        <CardHeader>
          <CardTitle className="text-base">
            {intl.formatMessage({ id: "mcp.connect.scripts_title", defaultMessage: "Scripts and API keys" })}
          </CardTitle>
          <CardDescription>
            {intl.formatMessage({
              id: "mcp.connect.scripts_intro",
              defaultMessage: "Call the HTTP API from your own code with an API key.",
            })}
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-wrap gap-2">
          <Button asChild size="sm" variant="outline">
            <Link href="/settings/api-keys">{intl.formatMessage({ id: "mcp.manage.api_keys", defaultMessage: "API keys" })}</Link>
          </Button>
          <Button asChild size="sm" variant="link">
            <Link href="/docs/api/quickstart" target="_blank" rel="noopener noreferrer">
              {intl.formatMessage({ id: "mcp.connect.api_docs", defaultMessage: "API docs" })}
              <ExternalLink className="ml-1.5 size-3.5" aria-hidden="true" />
            </Link>
          </Button>
        </CardContent>
      </Card>
    </div>
  );
}
