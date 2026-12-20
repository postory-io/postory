"use client"

import { useIntl } from "react-intl"
import { Button } from "@/components/ui/button"

/** The open post changed elsewhere while this window has unsaved edits: nothing is overwritten, Reload takes the new one. */
export function ComposerChangedBanner({ onReload, disabled }: { onReload: () => void; disabled?: boolean }) {
  const { formatMessage } = useIntl()
  return (
    <div role="status" data-testid="composer-changed-elsewhere"
      className="flex shrink-0 items-center gap-3 border-b border-wait/40 bg-wait/10 px-4 py-2 text-sm text-foreground">
      <p className="min-w-0 flex-1">
        {formatMessage({
          id: "composer.changed_elsewhere.body",
          defaultMessage: "This post was changed in a chat or another tab. Reload to see the new version. Your unsaved edits here will be lost.",
        })}
      </p>
      <Button type="button" variant="outline" size="sm" disabled={disabled} onClick={onReload}>
        {formatMessage({ id: "composer.toast.reload", defaultMessage: "Reload" })}
      </Button>
    </div>
  )
}
