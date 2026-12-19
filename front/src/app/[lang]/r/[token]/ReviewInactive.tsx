"use client"

import { useIntl } from "react-intl"
import { Logo } from "@/components/Logo"

/** The review link no longer answers (revoked, expired, never existed): the page and the live view's end state. */
export function ReviewInactive() {
  const intl = useIntl()
  return (
    <main data-testid="client-review-inactive" className="min-h-dvh bg-background px-4 py-6 sm:py-12">
      <div className="mx-auto max-w-xl">
        <Logo />
        <h1 className="mt-12 text-balance font-display text-2xl font-title leading-tight tracking-[-.03em] text-foreground sm:text-3xl">
          {intl.formatMessage({ id: "client_review.inactive_title", defaultMessage: "This review link is no longer active" })}
        </h1>
        <p className="mt-2 text-base text-muted-foreground">
          {intl.formatMessage({
            id: "client_review.inactive_body",
            defaultMessage: "Ask whoever sent it for a new link.",
          })}
        </p>
      </div>
    </main>
  )
}
