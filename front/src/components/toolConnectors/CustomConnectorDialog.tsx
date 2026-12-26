"use client"

import { useState } from "react"
import { Loader2, ShieldAlert } from "lucide-react"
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
import type { CustomToolConnector } from "@/services/toolConnectors"
import { cn } from "@/lib/utils"

import { toolConnectorErrorText, URL_ERROR_CODES } from "./toolConnectorText"

type SignIn = "oauth" | "api_key"

interface CustomConnectorDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** Reconnecting a custom server: its name and address filled in. */
  initial?: { name: string; url: string; signIn: SignIn } | null
  /** Starts the connect; a refusal is thrown back here and said under its field. */
  onSubmit: (custom: CustomToolConnector) => Promise<void>
  onCloseAutoFocus?: (event: Event) => void
}

/** "Add custom connector": a name, an HTTPS MCP address, and how it signs in. */
export function CustomConnectorDialog({ open, onOpenChange, initial, onSubmit, onCloseAutoFocus }: CustomConnectorDialogProps) {
  const intl = useIntl()
  return (
    <ResponsiveModal open={open} onOpenChange={onOpenChange} variant="dialog">
      <ResponsiveModalContent className="md:max-w-lg" data-testid="tool-connector-custom" onCloseAutoFocus={onCloseAutoFocus}>
        <ResponsiveModalHeader className="px-0 text-left md:px-6 md:pt-6">
          <ResponsiveModalTitle className="text-lg">
            {intl.formatMessage({ id: "tool_connectors.custom.title", defaultMessage: "Add custom connector" })}
          </ResponsiveModalTitle>
          <ResponsiveModalDescription>
            {intl.formatMessage({ id: "tool_connectors.custom.description", defaultMessage: "Any MCP server on a public HTTPS address." })}
          </ResponsiveModalDescription>
        </ResponsiveModalHeader>
        {open && <CustomFields key={initial?.url ?? "new"} initial={initial ?? null} onSubmit={onSubmit} onCancel={() => onOpenChange(false)} />}
      </ResponsiveModalContent>
    </ResponsiveModal>
  )
}

function CustomFields({ initial, onSubmit, onCancel }: { initial: CustomConnectorDialogProps["initial"]; onSubmit: CustomConnectorDialogProps["onSubmit"]; onCancel: () => void }) {
  const intl = useIntl()
  const [name, setName] = useState(initial?.name ?? "")
  const [url, setUrl] = useState(initial?.url ?? "")
  const [signIn, setSignIn] = useState<SignIn>(initial?.signIn ?? "oauth")
  const [apiKey, setApiKey] = useState("")
  const [errors, setErrors] = useState<{ name?: string; url?: string; key?: string; form?: string }>({})
  const [saving, setSaving] = useState(false)

  const trimmedUrl = url.trim()
  const canSave = !saving && !!trimmedUrl && (signIn === "oauth" || !!apiKey.trim())

  const submit = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!canSave) return
    // A name is what the chat calls it (`@slug`) and what Settings lists: it is asked for, not guessed.
    if (!name.trim()) {
      setErrors({ name: intl.formatMessage({ id: "tool_connectors.error.name_required", defaultMessage: "Enter a name for this connector." }) })
      return
    }
    if (!/^https:\/\//i.test(trimmedUrl)) {
      setErrors({ url: intl.formatMessage({ id: "tool_connectors.error.url_invalid", defaultMessage: "Enter a full HTTPS address, like https://example.com/mcp." }) })
      return
    }
    setErrors({})
    setSaving(true)
    try {
      await onSubmit({ url: trimmedUrl, name: name.trim(), apiKey: signIn === "api_key" ? apiKey.trim() : undefined })
    } catch (err) {
      const code = err instanceof ApiError ? err.code : null
      const text = toolConnectorErrorText(err, intl)
      if (code && URL_ERROR_CODES.has(code)) setErrors({ url: text })
      else if (code === "tool_connector_auth_rejected") setErrors({ key: text })
      else setErrors({ form: text })
    } finally {
      setSaving(false)
    }
  }

  const options: { value: SignIn; label: string }[] = [
    { value: "oauth", label: intl.formatMessage({ id: "tool_connectors.custom.sign_in_oauth", defaultMessage: "Sign in with the service" }) },
    { value: "api_key", label: intl.formatMessage({ id: "tool_connectors.custom.sign_in_key", defaultMessage: "API key or token" }) },
  ]

  return (
    <form onSubmit={(e) => void submit(e)} className="flex min-h-0 flex-1 flex-col">
      <div className="flex min-h-0 flex-1 flex-col gap-5 overflow-y-auto pt-4 md:px-6">
        <div className="space-y-2">
          <Label htmlFor="tool-connector-name">{intl.formatMessage({ id: "tool_connectors.custom.name", defaultMessage: "Name" })}</Label>
          <Input
            id="tool-connector-name"
            value={name}
            maxLength={80}
            onChange={(e) => setName(e.target.value)}
            placeholder={intl.formatMessage({ id: "tool_connectors.custom.name_placeholder", defaultMessage: "My research server" })}
            aria-invalid={!!errors.name || undefined}
            aria-describedby={errors.name ? "tool-connector-name-error" : undefined}
            data-testid="tool-connector-custom-name"
          />
          {errors.name && <p id="tool-connector-name-error" role="alert" className="text-xs text-block-text" data-testid="tool-connector-custom-name-error">{errors.name}</p>}
        </div>
        <div className="space-y-2">
          <Label htmlFor="tool-connector-url">{intl.formatMessage({ id: "tool_connectors.custom.url", defaultMessage: "MCP server URL" })}</Label>
          <Input
            id="tool-connector-url"
            type="url"
            inputMode="url"
            autoComplete="off"
            spellCheck={false}
            value={url}
            maxLength={2048}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="https://example.com/mcp"
            aria-invalid={!!errors.url || undefined}
            aria-describedby={errors.url ? "tool-connector-url-error" : undefined}
            className="font-mono"
            data-testid="tool-connector-custom-url"
          />
          {errors.url && <p id="tool-connector-url-error" role="alert" className="text-xs text-block-text" data-testid="tool-connector-custom-url-error">{errors.url}</p>}
        </div>
        <fieldset className="space-y-2">
          <legend className="mb-2 text-sm font-medium leading-none">
            {intl.formatMessage({ id: "tool_connectors.custom.sign_in", defaultMessage: "Sign-in" })}
          </legend>
          <div role="radiogroup" className="grid grid-cols-2 gap-1 rounded-lg bg-mass/70 p-1">
            {options.map((option) => (
              <button
                key={option.value}
                type="button"
                role="radio"
                aria-checked={signIn === option.value}
                onClick={() => setSignIn(option.value)}
                className={cn(
                  "tap-target min-h-9 cursor-pointer rounded-md px-3 text-[13px] outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring",
                  signIn === option.value ? "bg-card font-medium text-ink shadow-xs" : "text-dim hover:text-ink",
                )}
                data-testid={`tool-connector-custom-${option.value}`}
              >
                {option.label}
              </button>
            ))}
          </div>
        </fieldset>
        {signIn === "api_key" && (
          <div className="space-y-2">
            <Label htmlFor="tool-connector-key">{intl.formatMessage({ id: "tool_connectors.custom.key", defaultMessage: "API key or bearer token" })}</Label>
            <Input
              id="tool-connector-key"
              type="password"
              autoComplete="off"
              value={apiKey}
              maxLength={4096}
              onChange={(e) => setApiKey(e.target.value)}
              aria-invalid={!!errors.key || undefined}
              aria-describedby="tool-connector-key-hint"
              data-testid="tool-connector-custom-key"
            />
            {errors.key ? (
              <p id="tool-connector-key-hint" role="alert" className="text-xs text-block-text">{errors.key}</p>
            ) : (
              <p id="tool-connector-key-hint" className="text-xs text-muted-foreground">
                {intl.formatMessage({ id: "tool_connectors.custom.key_hint", defaultMessage: "Stored encrypted. It is never shown again." })}
              </p>
            )}
          </div>
        )}
        <p className="flex gap-2.5 rounded-lg border border-wait/40 bg-wait/10 px-3.5 py-3 text-[13px] leading-snug text-ink" data-testid="tool-connector-custom-warning">
          <ShieldAlert className="mt-px size-4 shrink-0 text-wait-text" aria-hidden />
          {intl.formatMessage({
            id: "tool_connectors.custom.warning",
            defaultMessage: "Add only servers you trust. Anything this server returns is read by the agent, and tools that change data ask you first.",
          })}
        </p>
        {errors.form && <p role="alert" className="text-sm text-block-text" data-testid="tool-connector-custom-error">{errors.form}</p>}
      </div>
      <div className="flex flex-col-reverse gap-2 pt-5 sm:flex-row sm:justify-end md:px-6 md:pb-6">
        <Button type="button" variant="outline" onClick={onCancel} disabled={saving}>
          {intl.formatMessage({ id: "common.cancel", defaultMessage: "Cancel" })}
        </Button>
        <Button type="submit" variant="accent" disabled={!canSave} data-testid="tool-connector-custom-submit">
          {saving && <Loader2 className="size-4 animate-spin" />}
          {intl.formatMessage({ id: "tool_connectors.custom.submit", defaultMessage: "Add connector" })}
        </Button>
      </div>
    </form>
  )
}
