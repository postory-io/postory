import { platformName } from "@/lib/platformNames";

import { PLATFORM_LABEL, type GalleryPlatform } from "./galleryData";

/** A gallery example's prompt as it was picked: its own words, the part to select, the network it names. */
export interface PromptOrigin {
  prompt: string;
  select: [number, number] | null;
  network: GalleryPlatform;
}

/** "an X post", "an Instagram caption", "a Threads post". */
const takesAn = (name: string) => name === "X" || /^[aeiou]/i.test(name);

/**
 * The example's prompt for the network the composer writes for: an example drawn
 * for Threads, used with an Instagram account picked in "Write for", says
 * "Instagram" — else the agent writes for the network the prompt names, not the
 * picked one (a network the message names wins). The first
 * whole-word mention of the example's network (our own prompt, en.json) takes
 * the picked network's name, its "a"/"an" with it; the selection moves with the
 * words. No network picked, the same one, or a prompt that does not name it: the
 * prompt as it is.
 */
export function retargetPrompt(origin: PromptOrigin, network: string | null): { text: string; select: [number, number] | null } {
  const same = { text: origin.prompt, select: origin.select };
  if (!network || network === origin.network) return same;
  const to = platformName(network);
  const from = PLATFORM_LABEL[origin.network];
  if (!to || to === from) return same;
  // A capture before the name, never a lookbehind: Safari before 16.4 cannot parse one (scripts/check-no-lookbehind.mjs).
  const hit = new RegExp(`(^|[^\\w-])${from}(?![\\w-])`).exec(origin.prompt);
  if (!hit) return same;
  const at = hit.index + hit[1].length;
  let head = origin.prompt.slice(0, at);
  const article = /\b(a|an|A|An) $/.exec(head);
  if (article) {
    const word = takesAn(to) ? "an" : "a";
    head = head.slice(0, article.index) + (article[1][0] === "A" ? word[0].toUpperCase() + word.slice(1) : word) + " ";
  }
  const text = head + to + origin.prompt.slice(at + from.length);
  const shift = text.length - origin.prompt.length;
  const select = origin.select && origin.select[0] >= at + from.length
    ? [origin.select[0] + shift, origin.select[1] + shift] as [number, number]
    : origin.select;
  return { text, select };
}
