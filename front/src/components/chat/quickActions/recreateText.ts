import type { IntlShape } from "react-intl"

/** "1 and 3", "1, 2 and 4": the copy is English only. */
const POST_LIST = new Intl.ListFormat("en", { style: "long", type: "conjunction" })

/**
 * The words a Recreate… puts in the composer (a post card's, the quick action's): the
 * post's board number, the ticked posts' numbers, or every post (0); "with <model>" when one was picked. Sent
 * unchanged they are that Recreate (the held turn decides, never these words);
 * edited, a message the agent reads.
 */
export function recreateText(formatMessage: IntlShape["formatMessage"], postNumber: number | readonly number[], modelName?: string | null): string {
  // Several ticked posts: "Recreate posts 1 and 3", a message the agent reads.
  if (typeof postNumber !== "number" && postNumber.length > 1) {
    const list = POST_LIST.format(postNumber.map(String))
    return modelName
      ? formatMessage({ id: "chat.recreate.posts_with_model", defaultMessage: "Recreate posts {list} with {model}" }, { list, model: modelName })
      : formatMessage({ id: "chat.recreate.posts", defaultMessage: "Recreate posts {list}" }, { list })
  }
  if (typeof postNumber !== "number") return recreateText(formatMessage, postNumber[0] ?? 0, modelName)
  if (postNumber > 0) {
    return modelName
      ? formatMessage({ id: "chat.recreate.post_with_model", defaultMessage: "Recreate post {n} with {model}" }, { n: postNumber, model: modelName })
      : formatMessage({ id: "chat.recreate.post", defaultMessage: "Recreate post {n}" }, { n: postNumber })
  }
  return modelName
    ? formatMessage({ id: "chat.recreate.all_with_model", defaultMessage: "Recreate all posts with {model}" }, { model: modelName })
    : formatMessage({ id: "chat.recreate.all", defaultMessage: "Recreate all posts" })
}
