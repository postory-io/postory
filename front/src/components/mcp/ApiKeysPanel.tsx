"use client";

import { useCallback, useEffect, useState } from "react";
import { useIntl } from "react-intl";
import { Loader2 } from "lucide-react";
import { toast } from "sonner";

import { ApiKeyUsageCard } from "@/components/mcp/ApiKeyUsageCard";
import { ApiKeyCard } from "@/components/mcp/ApiKeyCard";
import { ApiKeyCreateCard } from "@/components/mcp/ApiKeyCreateCard";
import { ApiKeySecretCard } from "@/components/mcp/ApiKeySecretCard";
import { API_DOCS_QUICKSTART, API_DOCS_SCOPES, DocsLink } from "@/components/mcp/apiDocsLinks";
import { OwnCopyKeyCard } from "@/components/mcp/ownCopy";
import { apiKeyErrorToast, isApiKeyStopped, useCreateApiKey } from "@/components/mcp/useCreateApiKey";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/services/api";
import {
  listApiKeys,
  revokeApiKey,
  rotateApiKey,
  updateApiKeyScopes,
  type ApiKey,
  type ApiKeysResponse,
} from "@/services/apiKeys";

/**
 * Settings → API keys. A key is a grant (`back/app/services/api_keys.py`): what
 * it may do is chosen like an AI app's permissions, it is refused from its next
 * call once revoked, and a revoke cancels the posts it queued. The plaintext
 * lives only in `shown` until "I've copied it" — never in the list, never
 * refetched.
 */
export function ApiKeysPanel() {
  const intl = useIntl();
  const [data, setData] = useState<ApiKeysResponse | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  // The create flow (and the one-time secret) is shared with /welcome's "Connect your AI".
  const { creating, shown, setShown, create: handleCreate } = useCreateApiKey((key) =>
    setData((current) => (current ? { ...current, keys: [key, ...current.keys] } : current))
  );

  const load = useCallback(async () => {
    setIsLoading(true);
    try {
      setData(await listApiKeys());
      setFailed(false);
    } catch (error) {
      console.error("Could not load API keys", error);
      setFailed(true);
    } finally {
      setIsLoading(false);
    }
  }, []);

  // Load-on-mount without a synchronous setState in the effect body
  // (`react-hooks/set-state-in-effect`), the `McpSettings` pattern.
  useEffect(() => {
    let active = true;
    listApiKeys()
      .then((answer) => active && setData(answer))
      .catch((error) => {
        console.error("Could not load API keys", error);
        if (active) setFailed(true);
      })
      .finally(() => active && setIsLoading(false));
    return () => {
      active = false;
    };
  }, []);

  const replaceKey = (key: ApiKey) =>
    setData((current) =>
      current ? { ...current, keys: current.keys.map((row) => (row.id === key.id ? key : row)) } : current
    );

  const handleRotate = async (key: ApiKey) => {
    setBusyId(key.id);
    try {
      const rotated = await rotateApiKey(key.id);
      replaceKey(rotated.key);
      setShown({ name: rotated.key.name, secret: rotated.secret, rotated: true });
    } catch (error) {
      // A stale page: the key was stopped since it loaded — show it stopped (no Rotate).
      if (isApiKeyStopped(error)) replaceKey({ ...key, status: "revoked" });
      apiKeyErrorToast(error, intl.formatMessage({ id: "mcp.keys.rotate_error", defaultMessage: "Could not rotate the key." }), intl);
    } finally {
      setBusyId(null);
    }
  };

  const handleScopes = async (key: ApiKey, scopes: string[]) => {
    setBusyId(key.id);
    try {
      const saved = await updateApiKeyScopes(key.id, scopes);
      replaceKey(saved);
      toast.success(
        intl.formatMessage(
          {
            id: "mcp.keys.edited",
            defaultMessage: "{name} was updated.{count, plural, =0 {} one { # queued post cancelled.} other { # queued posts cancelled.}}",
          },
          { name: key.name, count: saved.cancelled_schedules ?? 0 }
        )
      );
      return true;
    } catch (error) {
      if (isApiKeyStopped(error)) replaceKey({ ...key, status: "revoked" });
      // Revoked in another tab: its card (and this dialog) go.
      if (error instanceof ApiError && error.status === 404) {
        setData((current) => (current ? { ...current, keys: current.keys.filter((row) => row.id !== key.id) } : current));
      }
      apiKeyErrorToast(error, intl.formatMessage({ id: "mcp.keys.edit_error", defaultMessage: "Could not change the permissions." }), intl);
      return false;
    } finally {
      setBusyId(null);
    }
  };

  const handleRevoke = async (key: ApiKey) => {
    setBusyId(key.id);
    try {
      const { cancelled_schedules: cancelled = 0 } = await revokeApiKey(key.id);
      setData((current) => (current ? { ...current, keys: current.keys.filter((row) => row.id !== key.id) } : current));
      toast.success(
        intl.formatMessage(
          {
            id: "mcp.keys.revoked",
            defaultMessage: "{name} was revoked.{count, plural, =0 {} one { # queued post cancelled.} other { # queued posts cancelled.}}",
          },
          { name: key.name, count: cancelled }
        )
      );
    } catch (error) {
      apiKeyErrorToast(error, intl.formatMessage({ id: "mcp.keys.revoke_error", defaultMessage: "Could not revoke the key." }), intl);
    } finally {
      setBusyId(null);
    }
  };

  if (isLoading) {
    return (
      <div className="flex justify-center py-8">
        <Loader2 className="size-6 animate-spin text-muted-foreground" />
      </div>
    );
  }

  if (failed || !data) {
    return (
      <div role="alert" className="flex items-center justify-between gap-4 rounded-2xl border border-destructive/30 p-4 text-sm">
        <span>{intl.formatMessage({ id: "mcp.keys.load_error", defaultMessage: "Could not load your API keys." })}</span>
        <Button variant="outline" onClick={() => void load()}>
          {intl.formatMessage({ id: "mcp.manage.retry", defaultMessage: "Retry" })}
        </Button>
      </div>
    );
  }

  // A key a sign-out everywhere stopped still shows but takes no slot (the
  // server's cap counts the same way, `services/api_keys.create_key`).
  const workingKeys = data.keys.filter((key) => key.status === "active").length;

  // Sent by their own copy (`CloudLinkPanel`): the copy refuses any other key, so its card comes first.
  // Read here, not in a hook: this renders only in the browser, after the keys load.
  const fromCopy = new URLSearchParams(window.location.search).get("utm_source") === "self_hosted";
  const ownCopyCard = data.copies_offered && (
    <OwnCopyKeyCard busy={creating} disabled={workingKeys >= data.max_keys} onCreate={(name) => void handleCreate(name, [], "copy_key")} />
  );

  return (
    <div className="flex flex-col gap-6 pt-0" data-testid="api-keys-panel">
      {shown && (
        <ApiKeySecretCard
          name={shown.name}
          secret={shown.secret}
          rotated={shown.rotated}
          onDone={() => setShown(null)}
          docsHref={API_DOCS_QUICKSTART}
        />
      )}
      {fromCopy && ownCopyCard}
      <ApiKeyCreateCard
        busy={creating}
        disabled={workingKeys >= data.max_keys}
        onCreate={handleCreate}
        scopesHref={API_DOCS_SCOPES}
      />
      {!fromCopy && ownCopyCard}
      <ApiKeyUsageCard serverUrl={data.server_url} />
      {data.keys.length === 0 ? (
        <p className="text-sm text-muted-foreground" data-testid="api-keys-empty">
          {intl.formatMessage({ id: "mcp.keys.empty", defaultMessage: "No API keys yet." })}{" "}
          {intl.formatMessage(
            { id: "mcp.keys.empty_docs", defaultMessage: "How to use one: <link>Quickstart</link>." },
            { link: (chunks) => <DocsLink href={API_DOCS_QUICKSTART}>{chunks}</DocsLink> }
          )}
        </p>
      ) : (
        data.keys.map((key) => (
          <ApiKeyCard
            key={key.id}
            apiKey={key}
            busy={busyId === key.id}
            onRotate={() => handleRotate(key)}
            onRevoke={() => handleRevoke(key)}
            onSaveScopes={(scopes) => handleScopes(key, scopes)}
          />
        ))
      )}
    </div>
  );
}
