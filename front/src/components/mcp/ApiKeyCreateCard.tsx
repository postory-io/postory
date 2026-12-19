"use client";

import { useState, type FormEvent } from "react";
import { useIntl } from "react-intl";
import { Loader2 } from "lucide-react";

import { DocsLink } from "@/components/mcp/apiDocsLinks";
import { ApiKeyPermissionRows } from "@/components/mcp/ApiKeyPermissionRows";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

/**
 * A new key: a name and the same permission rows the consent page shows an AI
 * app (`permissions.ts`). "Postory drafts" is always on; a row that needs
 * another is unticked with it (`consentScopes`, the FE twin of
 * `scopes.drop_unmet`), exactly as at consent.
 */
export function ApiKeyCreateCard({
  busy,
  disabled,
  onCreate,
  hint,
  scopesHref,
}: {
  /** Replaces the card's own line, which points at "Use a key" below it on AI apps. */
  hint?: string;
  /** Where the docs explain each permission, linked under the rows. */
  scopesHref?: string;
  busy: boolean;
  /** At the cap: the form says so instead of failing on submit. */
  disabled: boolean;
  onCreate: (name: string, scopes: string[]) => Promise<boolean>;
}) {
  const intl = useIntl();
  const [name, setName] = useState("");
  const [scopes, setScopes] = useState<string[]>([]);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!name.trim()) return;
    if (await onCreate(name.trim(), scopes)) {
      setName("");
      setScopes([]);
    }
  };

  return (
    <Card data-testid="api-key-create">
      <CardHeader>
        <CardTitle className="text-base">
          {intl.formatMessage({ id: "mcp.keys.create_title", defaultMessage: "Create an API key" })}
        </CardTitle>
        <CardDescription>
          {hint ??
            intl.formatMessage({
              id: "mcp.keys.create_hint",
              defaultMessage: "For scripts, n8n and other tools. How to call with it: Use a key, below.",
            })}
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form className="flex flex-col gap-4" onSubmit={submit}>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="api-key-name">
              {intl.formatMessage({ id: "mcp.keys.name", defaultMessage: "Name" })}
            </Label>
            <Input
              id="api-key-name"
              value={name}
              maxLength={80}
              onChange={(event) => setName(event.target.value)}
              placeholder={intl.formatMessage({ id: "mcp.keys.name_placeholder", defaultMessage: "e.g. n8n workflow" })}
              data-testid="api-key-name"
              className="max-w-sm"
            />
          </div>
          <div className="flex flex-col gap-3 border-t pt-4">
            <ApiKeyPermissionRows scopes={scopes} disabled={busy || disabled} testIdPrefix="api-key-scope" onChange={setScopes} />
            {scopesHref && (
              <p className="text-xs text-muted-foreground" data-testid="api-key-scopes-docs">
                {intl.formatMessage(
                  { id: "mcp.keys.scopes_docs", defaultMessage: "What each permission allows: <link>Authentication</link> in the API docs." },
                  { link: (chunks) => <DocsLink href={scopesHref}>{chunks}</DocsLink> }
                )}
              </p>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <Button type="submit" size="sm" variant="accent" disabled={busy || disabled || !name.trim()} data-testid="api-key-create-submit">
              {busy && <Loader2 className="mr-1.5 size-3.5 animate-spin" aria-hidden="true" />}
              {intl.formatMessage({ id: "mcp.keys.create", defaultMessage: "Create key" })}
            </Button>
            {disabled && (
              <p className="text-xs text-muted-foreground" data-testid="api-key-cap">
                {intl.formatMessage({
                  id: "mcp.keys.cap",
                  defaultMessage: "You have the most keys allowed. Revoke one to create another.",
                })}
              </p>
            )}
          </div>
        </form>
      </CardContent>
    </Card>
  );
}
