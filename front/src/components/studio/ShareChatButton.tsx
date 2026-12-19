"use client"

import { useState } from "react"
import { Globe, Share2 } from "lucide-react"
import { useIntl } from "react-intl"
import { ShareChatDialog } from "@/components/share/ShareChatDialog"
import { Button } from "@/components/ui/button"
import { Hint } from "@/components/ui/tooltip"
import { useChatShare } from "@/hooks/useChatShare"

/**
 * The chat header's Share: opens the dialog that makes the chat public or private. A public
 * chat says so here the whole time, so its owner never forgets that others read what is written next.
 */
export function ShareChatButton({ sessionId, isProcessing }: { sessionId: string; isProcessing: boolean }) {
  const { formatMessage } = useIntl()
  const [open, setOpen] = useState(false)
  const share = useChatShare(sessionId, { enabled: !isProcessing || open, watch: true, surface: "chat" })
  const label = share.isPublic
    ? formatMessage({ id: "studio.share.public", defaultMessage: "Public" })
    : formatMessage({ id: "studio.share.button", defaultMessage: "Share" })
  const hint = share.isPublic
    ? formatMessage({ id: "studio.share.public_hint", defaultMessage: "Public chat: anyone with the link can read it" })
    : formatMessage({ id: "studio.share.hint", defaultMessage: "Share this chat" })
  const Icon = share.isPublic ? Globe : Share2
  return (
    <>
      <Hint content={hint}>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          aria-label={hint}
          aria-haspopup="dialog"
          data-testid="share-chat"
          data-public={share.isPublic || undefined}
          className="h-9 shrink-0 gap-1.5 px-2 text-muted-foreground hover:text-foreground max-sm:w-9 max-sm:px-0 data-[public]:text-spot-text"
          onClick={() => { setOpen(true); void share.retry() }}
        >
          <Icon aria-hidden className="size-4" strokeWidth={1.8} />
          <span className="max-sm:hidden">{label}</span>
        </Button>
      </Hint>
      <ShareChatDialog open={open} onOpenChange={setOpen} share={share} />
    </>
  )
}
