import type { Metadata } from "next"
import { notFound } from "next/navigation"
import { serverIntl } from "@/lib/i18n/serverIntl"
import { postPreviewMetadata } from "@/lib/linkMetadata"
import { ClientReviewView } from "./ClientReviewView"
import { loadReview } from "./loadReview"

export const dynamic = "force-dynamic"
export const revalidate = 0
export const fetchCache = "force-no-store"

type Props = { params: Promise<{ token: string }> }

// A client review link: someone's unpublished draft, opened by
// the person they sent it to. Never indexed, never cached, never a referrer;
// the response headers are next.config.ts' `/r/:token` rule, this the meta
// twin. No product analytics here at all (lib/analyticsPrivateRoutes).
// Its picture in a messenger is the post itself (`opengraph-image.tsx`).
export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { token } = await params
  const base: Metadata = { robots: { index: false, follow: false }, referrer: "no-referrer" }
  const [review, intl] = await Promise.all([loadReview(token), serverIntl()])
  const title = intl.formatMessage({ id: "client_review.tab_title", defaultMessage: "Review a post" })
  return { ...base, ...(review ? postPreviewMetadata(title, `/r/${token}`, review.accounts) : { title }) }
}

export default async function ClientReviewPage({ params }: Props) {
  const { token } = await params
  const review = await loadReview(token)
  if (!review) notFound()
  return <ClientReviewView token={token} initial={review} />
}
