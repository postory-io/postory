"use client"

import { Loader2 } from "lucide-react"
import { useIntl } from "react-intl"

import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { Button } from "@/components/ui/button"
import type { ToolConnectorCatalogEntry } from "@/services/toolConnectors"

import { catalogDescription } from "./catalogText"
import { ToolConnectorLogo } from "./ToolConnectorLogo"

/**
 * `?connect=<slug>` (a link the agent or an AI app gave): one question before the page
 * leaves for the service's sign-in, so a link alone never sends the user away.
 */
export function ConnectConfirmDialog({ entry, busy, onOpenChange, onConnect }: {
  entry: ToolConnectorCatalogEntry | null
  busy: boolean
  onOpenChange: (open: boolean) => void
  onConnect: () => void
}) {
  const intl = useIntl()
  return (
    <AlertDialog open={!!entry} onOpenChange={onOpenChange}>
      <AlertDialogContent data-testid="tool-connector-deeplink">
        <AlertDialogHeader>
          <div className="flex items-center gap-3">
            {entry && <ToolConnectorLogo logo={entry.logo} name={entry.name} />}
            <AlertDialogTitle>
              {intl.formatMessage({ id: "tool_connectors.deeplink_title", defaultMessage: "Connect {name}?" }, { name: entry?.name ?? "" })}
            </AlertDialogTitle>
          </div>
          <AlertDialogDescription>{entry && catalogDescription(intl, entry)}</AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel disabled={busy}>{intl.formatMessage({ id: "common.cancel", defaultMessage: "Cancel" })}</AlertDialogCancel>
          <Button variant="accent" onClick={onConnect} disabled={busy} data-testid="tool-connector-deeplink-connect">
            {busy && <Loader2 className="size-4 animate-spin" />}
            {intl.formatMessage({ id: "tool_connectors.connect", defaultMessage: "Connect" })}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}
