import type { IntlShape } from "react-intl";
import type { ComponentType } from "react";
import { Box, Clapperboard, Shapes, SwatchBook, UserRound } from "lucide-react";

import { RiVoiceprintLine } from "@/components/ui/reactIconsSubset";
import type { ElementCategory } from "@/types/elements";

type CategoryIcon = ComponentType<{ className?: string; "aria-hidden"?: boolean }>;

/** Each category's glyph: a text-only element's cover, the form's options, the gallery's tabs and chips; a voice
 * the voiceprint. */
export const CATEGORY_ICON: Record<ElementCategory, CategoryIcon> = {
  character: UserRound,
  prop: Box,
  location: Clapperboard,
  brand: SwatchBook,
  voice: RiVoiceprintLine,
  other: Shapes,
};

/** A category's name and its one line on how it is used (decision 3). */
export function categoryCopy(intl: IntlShape, category: ElementCategory): { label: string; hint: string } {
  switch (category) {
    case "character":
      return {
        label: intl.formatMessage({ id: "elements.category.character", defaultMessage: "Character" }),
        hint: intl.formatMessage({ id: "elements.category.character_hint", defaultMessage: "A person, mascot or animal that must look the same in every image and video." }),
      };
    case "prop":
      return {
        label: intl.formatMessage({ id: "elements.category.prop", defaultMessage: "Prop" }),
        hint: intl.formatMessage({ id: "elements.category.prop_hint", defaultMessage: "Your product or any object (packaging, a gadget, a mug), kept with its exact shape, label and markings." }),
      };
    case "location":
      return {
        label: intl.formatMessage({ id: "elements.category.location", defaultMessage: "Location" }),
        hint: intl.formatMessage({ id: "elements.category.location_hint", defaultMessage: "A scene your images and videos happen in: your studio, a shop, a room, a street at night." }),
      };
    case "brand":
      return {
        label: intl.formatMessage({ id: "elements.category.brand", defaultMessage: "Brand" }),
        hint: intl.formatMessage({ id: "elements.category.brand_hint", defaultMessage: "Your logo, colors, fonts, look and backgrounds. Images and videos use the logo where it fits and follow the colors and look." }),
      };
    case "voice":
      return {
        label: intl.formatMessage({ id: "elements.category.voice", defaultMessage: "Voice" }),
        hint: intl.formatMessage({ id: "elements.category.voice_hint", defaultMessage: "How a character speaks: one clean voice sample (MP3 or WAV, 2–15 s), such as an ElevenLabs voice-over. Videos on Seedance and HappyWan speak in it." }),
      };
    default:
      return {
        label: intl.formatMessage({ id: "elements.category.other", defaultMessage: "Other" }),
        hint: intl.formatMessage({ id: "elements.category.other_hint", defaultMessage: "Anything you reuse: a text, hashtags, a signature, a call to action, a photo or a video to follow." }),
      };
  }
}

/**
 * What the form's fields ask for, by the category picked (each says what this kind of element is
 * for); null: none picked yet.
 */
export function categoryPrompts(intl: IntlShape, category: ElementCategory | null): { name: string; slug: string; files: string; text: string } {
  switch (category) {
    case "character":
      return {
        slug: "mia",
        name: intl.formatMessage({ id: "elements.prompt.character_name", defaultMessage: "e.g. Mia, our mascot" }),
        files: intl.formatMessage({ id: "elements.prompt.character_files", defaultMessage: "Photos of them: the face and the full body, from a few angles" }),
        text: intl.formatMessage({ id: "elements.prompt.character_text", defaultMessage: "Who they are and how they look: age, style, what they wear, how they talk. Images and videos keep them the same." }),
      };
    case "prop":
      return {
        slug: "mug",
        name: intl.formatMessage({ id: "elements.prompt.prop_name", defaultMessage: "e.g. Our coffee mug" }),
        files: intl.formatMessage({ id: "elements.prompt.prop_files", defaultMessage: "Photos of your product or object, its label readable" }),
        text: intl.formatMessage({ id: "elements.prompt.prop_text", defaultMessage: "What it is and what must stay exact: shape, label, colors, size. Product shots and videos keep it as is." }),
      };
    case "location":
      return {
        slug: "studio",
        name: intl.formatMessage({ id: "elements.prompt.location_name", defaultMessage: "e.g. Our studio" }),
        files: intl.formatMessage({ id: "elements.prompt.location_files", defaultMessage: "Photos of the scene: wide shots of the room, shop or street" }),
        text: intl.formatMessage({ id: "elements.prompt.location_text", defaultMessage: "The scene: what is in it, its light and mood, the time of day. Images and videos are set here." }),
      };
    case "brand":
      return {
        slug: "acme",
        name: intl.formatMessage({ id: "elements.prompt.brand_name", defaultMessage: "e.g. Acme logo & colors" }),
        files: intl.formatMessage({ id: "elements.prompt.brand_files", defaultMessage: "Your logo, a brand board, a background for your screenshots or a sample in your style" }),
        text: intl.formatMessage({ id: "elements.prompt.brand_text", defaultMessage: "Your colors (#hex), fonts and tone. Images and videos follow them and show your logo where it fits." }),
      };
    case "voice":
      return {
        slug: "maya-voice",
        name: intl.formatMessage({ id: "elements.prompt.voice_name", defaultMessage: "e.g. Maya's voice" }),
        files: intl.formatMessage({ id: "elements.prompt.voice_files", defaultMessage: "One clean sample of the voice alone, 2–15 seconds, no music" }),
        text: intl.formatMessage({ id: "elements.prompt.voice_text", defaultMessage: "The voice in words: age, tone, accent, pace. Every video model reads it; Seedance and HappyWan also hear the sample." }),
      };
    case "other":
      return {
        slug: "sale-cta",
        name: intl.formatMessage({ id: "elements.prompt.other_name", defaultMessage: "e.g. Summer sale CTA" }),
        files: intl.formatMessage({ id: "elements.prompt.other_files", defaultMessage: "Any photo or video to reuse" }),
        text: intl.formatMessage({ id: "elements.prompt.other_text", defaultMessage: "Anything you reuse: a call to action, hashtags, a signature, a product description. It goes into your message as is." }),
      };
    default:
      return {
        slug: "mia",
        name: intl.formatMessage({ id: "elements.form.name_placeholder", defaultMessage: "e.g. Mia, our mascot" }),
        files: intl.formatMessage({ id: "elements.prompt.any_files", defaultMessage: "Photos or videos of what it is" }),
        text: intl.formatMessage({ id: "elements.form.text_placeholder", defaultMessage: "What it adds to your message: who Mia is, what you sell, a call to action" }),
      };
  }
}
