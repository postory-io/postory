import type { IntlShape } from "react-intl"

import { OWN_AI_KEYS } from "@/edition/aiKeys"
import { providerName, subscriptionProviderOf } from "@/lib/localAi"

/**
 * The AI image words shared by the dialog, a chat image card and the image turn's
 * result: why a generation failed or was refused (by its code), what
 * each model is good at, and a shape's name.
 */

/** Why a generation failed or was refused before it started, in the user's words. */
/** `subscription` names the subscription a local model's failure was on ("Codex"); by default the one its model id names. */
export function aiImageFailureText(code: string, intl: IntlShape, retryAt?: number | null, model?: string | null, subscription?: string | null): string {
  const name = subscription ?? subscriptionNameOf(model)
  switch (code) {
    case "rate_limited":
      return retryAt
        ? intl.formatMessage(
            { id: "ai_image.failed_rate_limited", defaultMessage: "Too many images this hour — try again at {time}." },
            { time: intl.formatTime(retryAt, { hour: "2-digit", minute: "2-digit" }) },
          )
        : intl.formatMessage({
            id: "ai_image.failed_rate_limited_later",
            defaultMessage: "Too many images this hour — try again later.",
          })
    case "refused_by_provider":
      return intl.formatMessage({
        id: "ai_image.failed_refused",
        defaultMessage: "The model wouldn't draw that. Try describing it differently.",
      })
    case "provider_unavailable":
      if (OWN_AI_KEYS) return intl.formatMessage({ id: "ai.no_key_cloud", defaultMessage: "This server has no working AI key for this model. Its administrator sets one in the server's .env file, or adds credits to the Postory Cloud account it is linked to." })
      // Our account at the provider, not the prompt: a retry now fails the same.
      return intl.formatMessage({
        id: "ai_image.failed_provider_unavailable",
        defaultMessage: "Image generation is unavailable right now — not because of your request.",
      })
    case "timeout":
      return intl.formatMessage({
        id: "ai_image.failed_timeout",
        defaultMessage: "That took too long. Try again.",
      })
    case "no_image":
      return intl.formatMessage({
        id: "ai_image.failed_no_image",
        defaultMessage: "The model didn't return an image. Try again or pick another model.",
      })
    case "post_unavailable":
      return intl.formatMessage({
        id: "ai_image.failed_post",
        defaultMessage: "This post can't take more media right now: it may be publishing or full.",
      })
    case "reference_unavailable":
      return intl.formatMessage({
        id: "ai_image.failed_reference_gone",
        defaultMessage: "One of the photos or element images can't be used any more: it was deleted or is over 30 days old. Remove it and try again.",
      })
    case "reference_not_image":
      return intl.formatMessage({
        id: "ai_image.failed_reference_not_image",
        defaultMessage: "Only images can be used as photos for the model, not videos.",
      })
    case "too_many_references":
      return intl.formatMessage({
        id: "ai_image.failed_too_many_photos",
        defaultMessage: "This model takes fewer photos, counting element images. Remove one and try again.",
      })
    case "image_target_unavailable":
      return intl.formatMessage({
        id: "ai_image.failed_target_gone",
        defaultMessage: "That post is no longer in this chat. Choose where the image goes and try again.",
      })
    case "cancelled":
      return intl.formatMessage({
        id: "ai_image.failed_cancelled",
        defaultMessage: "Stopped before the image was started.",
      })
    // A local run's subscription could not draw: never in production.
    // The model's state note beside it shows the command (the text menus' SectionStatusNote): not repeated here.
    case "subscription_logged_out":
      return name
        ? intl.formatMessage(
            { id: "ai_image.failed_subscription_logged_out", defaultMessage: "Your {name} subscription isn't logged in. Connect your account, then try again." },
            { name },
          )
        : intl.formatMessage({
            id: "ai_image.failed_subscription_logged_out_any",
            defaultMessage: "Your subscription isn't logged in. Connect your account, then try again.",
          })
    case "subscription_limited":
      return name
        ? intl.formatMessage(
            { id: "ai_image.failed_subscription_limited", defaultMessage: "Your {name} subscription usage limit is reached. Pick another model, or try again later." },
            { name },
          )
        : intl.formatMessage({
            id: "ai_image.failed_subscription_limited_any",
            defaultMessage: "Your subscription usage limit is reached. Pick another model, or try again later.",
          })
    case "subscription_unavailable":
      return intl.formatMessage({
        id: "ai_image.failed_subscription_unavailable",
        defaultMessage: "Local AI isn't running. Start it, then try again.",
      })
    // The answer was lost: the image may be running and paid for, so no word on the charge. Asked again, it is the same.
    case "start_failed":
      return intl.formatMessage({ id: "backdrop.error.failed", defaultMessage: "Something went wrong. Try again." })
    default:
      return intl.formatMessage({
        id: "ai_image.failed_generic",
        defaultMessage: "Something went wrong. Try again.",
      })
  }
}

/** More photos than the image's model takes, the prompt's elements images counted: held before it is sent. */
export function aiImageTooManyText(count: number, max: number, intl: IntlShape): string {
  return intl.formatMessage(
    { id: "ai_image.too_many_references", defaultMessage: "The model takes up to {max, plural, one {# photo} other {# photos}}, counting element images. This image has {count}." },
    { count, max },
  )
}

/** A prompt that may name an element, its pictures not known yet: no price and no send. */
export function aiImageCheckingText(intl: IntlShape): string {
  return intl.formatMessage({ id: "ai_image.checking_element", defaultMessage: "Checking your elements…" })
}

/** Refusals of a start the dialog words by their code; any other is "something went wrong". */
export const AI_IMAGE_START_REFUSALS: ReadonlySet<string> = new Set([
  "rate_limited", "reference_unavailable", "reference_not_image", "too_many_references", "post_unavailable",
  "image_target_unavailable",
])

/**
 * What each model is good at, beside its name, so a newcomer knows what the price
 * buys. Keyed by the model id (`back/app/services/images/models.py`); a model
 * without a line shows its name alone.
 */
export function aiImageModelHint(id: string, intl: IntlShape): string | null {
  switch (id) {
    case "google/gemini-nano-banana-3":
      return intl.formatMessage({ id: "ai_image.model_hint_nano", defaultMessage: "Fast, everyday images" })
    case "openai/gpt-image-2.6-flare":
      return intl.formatMessage({ id: "ai_image.model_hint_gpt", defaultMessage: "Best at following complex prompts" })
    case "x-ai/grok-imagine-image-2.0":
      return intl.formatMessage({ id: "ai_image.model_hint_grok", defaultMessage: "Photoreal, eye-catching images" })
    case "bytedance-seed/seedream-5-5":
      return intl.formatMessage({ id: "ai_image.model_hint_seedream", defaultMessage: "Detailed, high-resolution images" })
    case "black-forest-labs/flux-3-1-image":
      return intl.formatMessage({ id: "ai_image.model_hint_flux", defaultMessage: "Fastest and cheapest, good with text" })
    case "codex-subscription-image":
      return intl.formatMessage({ id: "ai_image.model_hint_codex_subscription", defaultMessage: "On your ChatGPT subscription" })
    case "grok-subscription-image":
      return intl.formatMessage({ id: "ai_image.model_hint_grok_subscription", defaultMessage: "On your Grok subscription" })
    case "gemini-subscription-image":
      return intl.formatMessage({ id: "ai_image.model_hint_gemini_subscription", defaultMessage: "On your Google AI plan" })
    default:
      return null
  }
}

/** A model's name in its menu row: a subscription's under its section's header, which says the subscription
 * ("ChatGPT Images", no line repeating it); any other's own label. A new subscription model adds its
 * short name here, else shows its label. */
export function aiImageRowLabel(model: { id: string; label: string }, intl: IntlShape): string {
  switch (model.id) {
    case "codex-subscription-image":
      return intl.formatMessage({ id: "ai_image.model_name_codex_subscription", defaultMessage: "ChatGPT Images" })
    case "grok-subscription-image":
      return intl.formatMessage({ id: "ai_image.model_name_grok_subscription", defaultMessage: "Grok Imagine" })
    case "gemini-subscription-image":
      return intl.formatMessage({ id: "ai_image.model_name_gemini_subscription", defaultMessage: "Nano Banana" })
    default:
      return model.label
  }
}

/** The subscription a model id draws on, by name ("Codex"); null for an API model. */
function subscriptionNameOf(model: string | null | undefined): string | null {
  const provider = subscriptionProviderOf(model)
  return provider ? providerName(provider) : null
}

/** A shape's name; "match" is "Like the photo". */
export function aiImageAspectLabel(aspect: string, intl: IntlShape): string {
  if (aspect === "1:1") return intl.formatMessage({ id: "ai_image.aspect_square", defaultMessage: "Square 1:1" })
  if (aspect === "4:5") return intl.formatMessage({ id: "ai_image.aspect_portrait", defaultMessage: "Portrait 4:5" })
  if (aspect === "9:16") return intl.formatMessage({ id: "ai_image.aspect_tall", defaultMessage: "Tall 9:16" })
  if (aspect === "16:9") return intl.formatMessage({ id: "ai_image.aspect_wide", defaultMessage: "Wide 16:9" })
  if (aspect === "match") return intl.formatMessage({ id: "ai_image.aspect_match", defaultMessage: "Like the photo" })
  return aspect
}

/** "up to N credits": the most one image costs (what Generate and Regenerate show); 0 — only a local subscription's
 * model — "free (subscription)". */
export function aiImagePriceText(credits: number, intl: IntlShape): string {
  if (credits === 0) return intl.formatMessage({ id: "ai_image.model_price_subscription", defaultMessage: "free (subscription)" })
  return intl.formatMessage(
    { id: "ai_image.model_price", defaultMessage: "up to {credits, plural, one {# credit} other {# credits}}" },
    { credits },
  )
}
