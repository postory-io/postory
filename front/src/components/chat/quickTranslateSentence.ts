import type { IntlShape } from "react-intl"
import type { DropdownOption } from "@/types/reference"
import { languageDisplayName } from "@/utils/languageName"

/**
 * The Translate quick action's sentence for the user's message box, in the UI
 * language ("" when nothing is picked). What it shows only: the send carries
 * intent "translate" with the picked languages, and the server reads those,
 * never this sentence.
 */
export function quickTranslateSentence(
  intl: Pick<IntlShape, "formatMessage" | "formatDisplayName" | "locale">,
  translations: readonly Pick<DropdownOption, "slug" | "name">[],
): string {
  if (translations.length === 0) return ""
  const names = translations.map((t) => languageDisplayName(intl, t.slug, t.name, { midSentence: true })).join(", ")
  return intl.formatMessage(
    { id: "chat.quick.translate_sentence", defaultMessage: "Add {names} {count, plural, one {translation} other {translations}}." },
    { names, count: translations.length },
  )
}
