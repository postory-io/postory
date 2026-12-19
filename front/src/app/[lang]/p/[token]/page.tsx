import type { Metadata } from "next"
import { notFound } from "next/navigation"
import { serverIntl } from "@/lib/i18n/serverIntl"
import { postPreviewMetadata } from "@/lib/linkMetadata"
import { loadPreview } from "./loadPreview"
import { SharedPostView } from "./SharedPostView"

export const dynamic = "force-dynamic"
export const revalidate = 0
export const fetchCache = "force-no-store"

type Props = { params: Promise<{ token: string }> }

// A shared post preview: never indexed. The response
// header is next.config.ts' `/p/:token` rule; this is the meta twin. Its picture in a
// messenger is the post itself (`opengraph-image.tsx`).
export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { token } = await params
  const robots = { index: false, follow: false }
  const [preview, intl] = await Promise.all([loadPreview(token), serverIntl()])
  const title = intl.formatMessage({ id: "share_preview.tab_title", defaultMessage: "Post preview" })
  return { robots, ...(preview ? postPreviewMetadata(title, `/p/${token}`, preview.accounts) : { title }) }
}

export default async function SharedPostPage({ params }: Props) {
  const { token } = await params
  const preview = await loadPreview(token)
  if (!preview) notFound()
  return <SharedPostView preview={preview} />
}
