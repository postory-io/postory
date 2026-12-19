/** One picture of an element: a file of the user's Media. */
export interface ElementFile {
  assetId: string;
  /** Null once the file is gone. */
  url: string | null;
  width: number | null;
  height: number | null;
  altText: string | null;
  /** False: the file was deleted from Media; the item works without it. */
  available: boolean;
  /** A video is what an AI video follows; an audio is a voice's sample; null once the file is gone. */
  mediaType?: "image" | "video" | "audio" | null;
  /** A video's or an audio's length (s), when the library has read it. */
  durationSeconds?: number | null;
  /** The file's name in Media (a voice's sample is shown by it). */
  fileName?: string | null;
}

/** What an element is, which says how a chat, an image or a video uses it (back/app/models/element.py). */
export type ElementCategory = "character" | "prop" | "location" | "brand" | "voice" | "other";

export const ELEMENT_CATEGORIES: readonly ElementCategory[] = ["character", "prop", "location", "brand", "voice", "other"];

/** The categories that take photos only (back/app/models/element.py PHOTO_ONLY): the models take who or what is
 *  in a picture from photos, a reference video carries motion. */
export const PHOTO_ONLY_CATEGORIES: readonly ElementCategory[] = ["character", "prop", "location"];

/** A voice keeps one audio sample, an MP3 or WAV of this length (back/app/models/element.py VOICE_SAMPLE_*); only a voice keeps audio. */
export const VOICE_SAMPLE_MIN_SECONDS = 2;
export const VOICE_SAMPLE_MAX_SECONDS = 15;

/** Another element an element links to (a character's voice, places and props; who a voice, a place or a prop belongs to). */
export interface ElementLink {
  id: string;
  slug: string;
  name: string;
}

/** A character keeps at most this many places, and as many props (back/app/services/elements.py). */
export const ELEMENT_LOCATIONS_MAX = 20;

/** An element: a saved text and files (a name, a color, a logo…), put in the chat by its `@slug`. */
export interface Element {
  id: string;
  name: string;
  /** Kebab-case, starts with a letter, unique per user: what `@slug` in the composer inserts. */
  slug: string;
  text: string;
  category: ElementCategory;
  images: ElementFile[];
  order: number;
  lastUsedAt: string | null;
  createdAt: string;
  updatedAt: string;
  /** A character's own voice: a video naming the character speaks in it. Null on every other category. */
  voice: ElementLink | null;
  /** A character's places, for the chat to offer (never used by default). Empty on every other category. */
  locations: ElementLink[];
  /** A character's props, its clothes and things (never used by default). Empty on every other category. */
  props: ElementLink[];
  /** On a voice: the characters speaking in it; on a location or a prop: the characters listing it. Empty otherwise. */
  characters: ElementLink[];
}

export interface ElementsList {
  items: Element[];
  /** How many items one user may keep. */
  limit: number;
}

/** What the form saves. */
export interface ElementDraft {
  name: string;
  /** Left out: derived from the name on the server (a new item). */
  slug?: string;
  text: string;
  /** Required with files; left out with none, the server makes it `other`. */
  category?: ElementCategory;
  /** The images' Media files, in their order. Left out: as they are. */
  assetIds?: string[];
  /** A character's voice (an element id); "" unlinks it. Left out: as it is. */
  voice?: string;
  /** A character's places (element ids), replacing its list. Left out: as they are. */
  locations?: string[];
  /** A character's props (element ids), replacing its list. Left out: as they are. */
  props?: string[];
  /** A voice's, a location's or a prop's characters (element ids), replacing them. Left out: as they are. */
  characters?: string[];
}

export type UpdateElementRequest = Partial<ElementDraft> & { order?: number };

/** The API's caps (back/app/schemas/element.py). */
export const ELEMENT_NAME_MAX = 80;
export const ELEMENT_SLUG_MAX = 64;
export const ELEMENT_TEXT_MAX = 2000;
export const ELEMENT_FILES_MAX = 4;
