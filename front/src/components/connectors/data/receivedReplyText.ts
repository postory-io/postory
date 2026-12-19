/**
 * The @mentions X prepends to every reply, stripped for display.
 *
 * X writes the reply chain's handles at the start of a reply's text
 * ("@janet @someone thanks!") and hides them in its own UI. Shown raw, every
 * row of the "Replies to your posts" list opens with the user's own handle and
 * every "Your answer" opens with the handle of the person it answers — noise the
 * row's layout already states.
 *
 * Only the LEADING run is ever touched, and only when it contains the handle X
 * would have added; a mention in the middle of the text is something the author
 * wrote and stays. A text that is nothing but mentions is returned whole, so a
 * row never renders an empty body.
 */

/** X handles are 1–15 of `[A-Za-z0-9_]`. */
const LEADING_MENTIONS = /^(?:@([A-Za-z0-9_]{1,15})\s+)+/;
const HANDLE = /@([A-Za-z0-9_]{1,15})/g;

function stripLeadingRunContaining(text: string, handle: string | null | undefined): string {
  const wanted = (handle ?? "").replace(/^@/, "").toLowerCase();
  if (!wanted) return text;
  const run = LEADING_MENTIONS.exec(text);
  if (!run) return text;
  const handles = Array.from(run[0].matchAll(HANDLE), (m) => m[1].toLowerCase());
  if (!handles.includes(wanted)) return text;
  const rest = text.slice(run[0].length);
  return rest.trim() ? rest : text;
}

/** A reply someone left: drop the leading mentions when they include the account's own handle. */
export function receivedReplyDisplayText(
  text: string | null,
  ownUsername: string | null | undefined,
): string | null {
  return text ? stripLeadingRunContaining(text, ownUsername) : text;
}

/**
 * The quote line's parent text. Only a parent of kind `reply` carries X's
 * auto-mentions — a post opening with a mention is the user's own words. The
 * item does not name the author that reply answered, so with no handle the
 * whole leading run goes whenever non-mention text follows it.
 */
export function parentQuoteDisplayText(
  text: string | null,
  kind: "post" | "reply" | null,
  repliedToUsername?: string | null,
): string | null {
  if (!text || kind !== "reply") return text;
  if (repliedToUsername) return stripLeadingRunContaining(text, repliedToUsername);
  const run = LEADING_MENTIONS.exec(text);
  const rest = run ? text.slice(run[0].length) : "";
  return run && rest.trim() ? rest : text;
}

/** The user's answer: drop the leading mentions when they include the replied-to author. */
export function answerDisplayText(
  text: string | null,
  repliedToUsername: string | null | undefined,
): string | null {
  return text ? stripLeadingRunContaining(text, repliedToUsername) : text;
}
