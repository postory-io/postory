"use client"

import type { ReactNode } from "react"
import { FormattedMessage } from "react-intl"
import { cn } from "@/lib/utils"

const link = (href: string) => function DeclarationLink(chunks: ReactNode) {
  return (
    <a key={href} href={href} target="_blank" rel="noopener noreferrer" className="underline underline-offset-2 hover:text-foreground">
      {chunks}
    </a>
  )
}
const links = {
  a: link("https://www.tiktok.com/legal/page/global/music-usage-confirmation/en"),
  b: link("https://www.tiktok.com/legal/page/global/bc-policy/en"),
}

/** TikTok's Content Sharing Guidelines: what the user agrees to, said beside the button that posts there. */
export function TikTokDeclaration({ branded, className }: { branded: boolean; className?: string }) {
  return (
    <p data-testid="tiktok-declaration" className={cn("text-xs leading-snug text-muted-foreground", className)}>
      {branded
        ? <FormattedMessage id="tiktok.review.declaration_branded" values={links}
            defaultMessage="By posting, you agree to TikTok's <b>Branded Content Policy</b> and <a>Music Usage Confirmation</a>." />
        : <FormattedMessage id="tiktok.review.declaration" values={links}
            defaultMessage="By posting, you agree to TikTok's <a>Music Usage Confirmation</a>." />}
    </p>
  )
}
