import type { IntlShape, MessageDescriptor } from "react-intl"

import type { Skill } from "@/types/skill"

/** The defaults' names and "when to use", by slug (the back's `skill_defaults.py`, whose text the model reads). */
const DEFAULTS: Record<string, { name: MessageDescriptor; description: MessageDescriptor }> = {
  "fix-format": {
    name: { id: "skills.default.fix_format.name", defaultMessage: "Fix & Format" },
    description: { id: "skills.default.fix_format.description", defaultMessage: "Fix grammar, spelling and typos and format the post for easy reading" },
  },
  "writing-style": {
    name: { id: "skills.default.writing_style.name", defaultMessage: "Writing style" },
    description: { id: "skills.default.writing_style.description", defaultMessage: "Postory's style rules for every post it writes: short paragraphs, no emoji or hashtags unless asked, no em dashes, no clichés. Turn it off to write by your own rules." },
  },
  "post-from-thoughts": {
    name: { id: "skills.default.post_from_thoughts.name", defaultMessage: "Post from my thoughts" },
    description: { id: "skills.default.post_from_thoughts.description", defaultMessage: "Turns your thoughts or notes into 3 posts: one close to your words, two from new angles. Use when asked for several posts from pasted notes or thoughts." },
  },
  "post-from-youtube-link": {
    name: { id: "skills.default.post_from_youtube_link.name", defaultMessage: "Post from YouTube link" },
    description: { id: "skills.default.post_from_youtube_link.description", defaultMessage: "Turns the video at a YouTube link into 3 posts from different angles. Use when asked for several posts from a YouTube video." },
  },
  "post-from-link": {
    name: { id: "skills.default.post_from_link.name", defaultMessage: "Post from link" },
    description: { id: "skills.default.post_from_link.description", defaultMessage: "Turns an article or page into 3 posts from different angles. Use when asked for several posts from a link." },
  },
  "viral-post": {
    name: { id: "skills.default.viral_post.name", defaultMessage: "Viral post" },
    description: { id: "skills.default.viral_post.description", defaultMessage: "Writes a post built to go viral: hook, re-hook, proof. Use when asked for a viral post" },
  },
  "create-character": {
    name: { id: "skills.default.create_character.name", defaultMessage: "Create character" },
    description: { id: "skills.default.create_character.description", defaultMessage: "Draws one character sheet of a person, animal or mascot, from words or from a photo (an avatar of the very person in it): the face close up and the whole body from several sides, to keep one hero across images and videos. Use to create or design a character or an avatar, or for a character sheet." },
  },
  "create-location": {
    name: { id: "skills.default.create_location.name", defaultMessage: "Create location" },
    description: { id: "skills.default.create_location.description", defaultMessage: "Draws one sheet of an empty place to reuse across images and videos: from a photo, that shot with every person removed and the frame widened; from words, the angles its shots need. Use to create a location, a set or a background to reuse, or for a location sheet." },
  },
}

/**
 * The skill as a list shows it: a default the user never edited has its name and "when to
 * use" in their language. English keeps the server's own words, and so does every skill of
 * theirs. For drawing only: what is edited, copied or sent is the skill itself.
 */
export function shownSkill(intl: IntlShape, skill: Skill): Skill {
  if (!skill.isDefault || skill.customized || intl.locale.startsWith("en") || !Object.hasOwn(DEFAULTS, skill.slug)) return skill
  const own = DEFAULTS[skill.slug]
  return { ...skill, name: intl.formatMessage(own.name), description: intl.formatMessage(own.description) }
}
