import type { IntlShape, MessageDescriptor } from "react-intl"

import type { DropdownOption, ReferenceItem } from "@/types/reference"

/**
 * A post format's name in the UI language. The backend sends
 * `referenceData.postTypes[]` in English, keyed by `slug`; the option keeps the
 * backend name (what the chat sends the agent), this is only what we show.
 * English shows the backend text as is; a slug this table does not know falls
 * back to it in every language. Its description goes the same way.
 */
const POST_TYPE_NAMES: Record<string, MessageDescriptor> = {
  one_liner: { id: "post_types.one_liner.name", defaultMessage: "One-Liner" },
  thread: { id: "post_types.thread.name", defaultMessage: "Thread" },
  listicle: { id: "post_types.listicle.name", defaultMessage: "Listicle" },
}

const POST_TYPE_DESCRIPTIONS: Record<string, MessageDescriptor> = {
  one_liner: { id: "post_types.one_liner.description", defaultMessage: "One sentence, up to 150 characters." },
  thread: { id: "post_types.thread.description", defaultMessage: "Connected posts that unfold a story or argument." },
  listicle: { id: "post_types.listicle.description", defaultMessage: "A list of tips, facts or insights." },
}

type LabelIntl = Pick<IntlShape, "formatMessage" | "locale">

function bySlug(intl: LabelIntl, table: Record<string, MessageDescriptor>, slug: string, fallback: string): string {
  if (intl.locale.toLowerCase().startsWith("en")) return fallback
  const descriptor = Object.prototype.hasOwnProperty.call(table, slug) ? table[slug] : undefined
  return descriptor ? intl.formatMessage(descriptor) : fallback
}

export function postTypeName(intl: LabelIntl, slug: string, fallback: string): string {
  return bySlug(intl, POST_TYPE_NAMES, slug, fallback)
}

export function postTypeDescription(intl: LabelIntl, slug: string, fallback: string): string {
  return bySlug(intl, POST_TYPE_DESCRIPTIONS, slug, fallback)
}

/**
 * The format a composer or chat holds, if the backend still lists it: a
 * retired one is no format (Auto), shown and sent as none. Its slug and name
 * only: the description is the server's.
 */
export function listedPostType(
  option: DropdownOption | null | undefined,
  postTypes: readonly Pick<ReferenceItem, "slug" | "name">[],
): DropdownOption | null {
  const listed = option ? postTypes.find((t) => t.slug === option.slug) : undefined
  return listed ? { slug: listed.slug, name: listed.name } : null
}

/** Every message id this module can emit — for the catalogue test. */
export const POST_TYPE_MESSAGE_IDS: string[] = Object.values(POST_TYPE_NAMES).map((descriptor) => String(descriptor.id))
