"use client"

import { useIntl } from "react-intl"
import { Logo } from "@/components/Logo"

/** A revoked or unknown preview link: a real 404 with no hint which. */
export default function SharedPostNotFound() {
  const intl = useIntl()
  return (
    <main data-testid="shared-post-not-found" className="min-h-screen bg-background px-4 py-10">
      <div className="mx-auto max-w-xl">
        <Logo />
        <h1 className="mt-10 text-2xl font-semibold text-foreground">
          {intl.formatMessage({ id: "shared_post.not_found_title", defaultMessage: "This preview isn't available" })}
        </h1>
        <p className="mt-2 text-sm text-muted-foreground">
          {intl.formatMessage({
            id: "shared_post.not_found_body",
            defaultMessage: "The link was turned off or never existed. Ask whoever sent it for a new one.",
          })}
        </p>
      </div>
    </main>
  )
}
