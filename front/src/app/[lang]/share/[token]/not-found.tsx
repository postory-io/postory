"use client"

import Link from "next/link"
import { useIntl } from "react-intl"
import { Logo } from "@/components/Logo"
import { StartOwnChatButton } from "./StartOwnChat"

/** A chat made private, deleted or never there: a real 404 with no hint which. */
export default function SharedChatNotFound() {
  const intl = useIntl()
  return (
    <main data-testid="shared-chat-not-found" className="min-h-dvh bg-background px-4 py-10">
      <div className="mx-auto max-w-xl">
        <Link href="/" className="inline-flex">
          <Logo />
        </Link>
        <h1 className="mt-10 text-balance text-2xl font-title text-foreground">
          {intl.formatMessage({ id: "shared_chat.not_found_title", defaultMessage: "This chat isn't available" })}
        </h1>
        <p className="mt-2 text-pretty text-base text-muted-foreground">
          {intl.formatMessage({
            id: "shared_chat.not_found_body",
            defaultMessage: "It's private now or never existed. Ask whoever sent the link for a new one.",
          })}
        </p>
        <StartOwnChatButton className="mt-6" />
      </div>
    </main>
  )
}
