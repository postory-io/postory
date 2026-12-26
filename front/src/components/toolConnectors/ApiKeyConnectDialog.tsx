"use client"

import { useState } from "react"
import { ExternalLink, Loader2 } from "lucide-react"
import { useIntl } from "react-intl"

import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import {
  ResponsiveModal,
  ResponsiveModalContent,
  ResponsiveModalDescription,
  ResponsiveModalHeader,
  ResponsiveModalTitle,
} from "@/components/ui/responsive-modal"
import { ApiError } from "@/services/api"
import type { ToolConnectorCatalogEntry } from "@/services/toolConnectors"

import { catalogDescription } from "./catalogText"
import { ToolConnectorLogo } from "./ToolConnectorLogo"
import { toolConnectorErrorText } from "./toolConnectorText"

/**
 * A catalog connector that signs in with the user's API key (`auth: "api_key"`, MiniMax):
 * the key is pasted here, where to make one is linked, and a refused key is said under it.
 */
export function ApiKeyConnectDialog({ entry, onOpenChange, onSubmit }: {
  entry: ToolConnectorCatalogEntry | null
  onOpenChange: (open: boolean) => void
  /** Starts the connect with the key; a refusal is thrown back here. */
  onSubmit: (entry: ToolConnectorCatalogEntry, apiKey: string) => Promise<void>
}) {
  const intl = useIntl()
  return (
    <ResponsiveModal open={!!entry} onOpenChange={onOpenChange} variant="dialog">
      <ResponsiveModalContent className="md:max-w-md" data-testid="tool-connector-key-dialog">
        <ResponsiveModalHeader className="px-0 text-left md:px-6 md:pt-6">
          <div className="flex items-center gap-3">
            {entry && <ToolConnectorLogo logo={entry.logo} name={entry.name} />}
            <ResponsiveModalTitle className="text-lg">
              {intl.formatMessage({ id: "tool_connectors.key_connect.title", defaultMessage: "Connect {name}" }, { name: entry?.name ?? "" })}
            </ResponsiveModalTitle>
          </div>
          <ResponsiveModalDescription>{entry && catalogDescription(intl, entry)}</ResponsiveModalDescription>
        </ResponsiveModalHeader>
        {entry && <KeyFields key={entry.slug} entry={entry} onSubmit={onSubmit} onCancel={() => onOpenChange(false)} />}
      </ResponsiveModalContent>
    </ResponsiveModal>
  )
}

function KeyFields({ entry, onSubmit, onCancel }: {
  entry: ToolConnectorCatalogEntry
  onSubmit: (entry: ToolConnectorCatalogEntry, apiKey: string) => Promise<void>
  onCancel: () => void
}) {
  const intl = useIntl()
  const [apiKey, setApiKey] = useState("")
  const [error, setError] = useState<{ key?: string; form?: string }>({})
  const [saving, setSaving] = useState(false)
  const canSave = !saving && !!apiKey.trim()

  const submit = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!canSave) return
    setError({})
    setSaving(true)
    try {
      await onSubmit(entry, apiKey.trim())
    } catch (err) {
      const code = err instanceof ApiError ? err.code : null
      const text = toolConnectorErrorText(err, intl)
      setError(code === "tool_connector_auth_rejected" || code === "tool_connector_api_key_required" ? { key: text } : { form: text })
    } finally {
      setSaving(false)
    }
  }

  return (
    <form onSubmit={(e) => void submit(e)} className="flex min-h-0 flex-1 flex-col">
      <div className="space-y-2 pt-3 md:px-6">
        <Label htmlFor="tool-connector-catalog-key">
          {intl.formatMessage({ id: "tool_connectors.key_connect.label", defaultMessage: "{name} API key" }, { name: entry.name })}
        </Label>
        <Input
          id="tool-connector-catalog-key"
          type="password"
          autoComplete="off"
          autoFocus
          value={apiKey}
          maxLength={4096}
          onChange={(e) => setApiKey(e.target.value)}
          aria-invalid={!!error.key || undefined}
          aria-describedby="tool-connector-catalog-key-hint"
          data-testid="tool-connector-key-input"
        />
        {error.key ? (
          <p id="tool-connector-catalog-key-hint" role="alert" className="text-xs text-block-text">{error.key}</p>
        ) : (
          <p id="tool-connector-catalog-key-hint" className="text-xs text-muted-foreground">
            {intl.formatMessage({ id: "tool_connectors.custom.key_hint", defaultMessage: "Stored encrypted. It is never shown again." })}
          </p>
        )}
        {entry.key_url && (
          <a
            href={entry.key_url}
            target="_blank"
            rel="noopener noreferrer"
            className="tap-target inline-flex w-fit items-center gap-1 text-sm font-medium text-spot-text hover:underline"
            data-testid="tool-connector-key-link"
          >
            {intl.formatMessage({ id: "tool_connectors.key_connect.get_key", defaultMessage: "Create a key in your {name} account" }, { name: entry.name })}
            <ExternalLink className="size-3.5" aria-hidden />
          </a>
        )}
        {error.form && <p role="alert" className="text-sm text-block-text" data-testid="tool-connector-key-error">{error.form}</p>}
      </div>
      <div className="flex flex-col-reverse gap-2 pt-5 sm:flex-row sm:justify-end md:px-6 md:pb-6">
        <Button type="button" variant="outline" onClick={onCancel} disabled={saving}>
          {intl.formatMessage({ id: "common.cancel", defaultMessage: "Cancel" })}
        </Button>
        <Button type="submit" variant="accent" disabled={!canSave} data-testid="tool-connector-key-submit">
          {saving && <Loader2 className="size-4 animate-spin" />}
          {intl.formatMessage({ id: "tool_connectors.connect", defaultMessage: "Connect" })}
        </Button>
      </div>
    </form>
  )
}
