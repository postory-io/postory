import type { LocalAiProvider, UserResponse } from "@/types/auth"

/**
 * The local subscription providers (Claude, Codex, and each one the server adds), read from the user
 * (`UserResponse.local_ai_providers`, served only while Postory runs locally with the mode available). No screen
 * names a provider in code: a new one shows with its toggle, sections and notes from this data alone.
 */

/** A subscription model's or image model's id is `<provider>-subscription[-…]` (`back/app/services/llm/local_ai_contracts.py`,
 * `back/local_ai/catalogue.py`): a stored choice keeps its provider when the optional local catalogue is absent. */
const SUBSCRIPTION_ID = /^([a-z0-9]+)-subscription(?:-|$)/

/** The provider of a subscription model or image model id, else null (an API model). */
export function subscriptionProviderOf(id: string | null | undefined): string | null {
  return (id && SUBSCRIPTION_ID.exec(id)?.[1]) || null
}

/** An assistant edit's execution source for a provider: `claude_subscription`. */
export type SubscriptionSource = `${string}_subscription`

export function subscriptionSource(provider: string): SubscriptionSource {
  return `${provider}_subscription`
}

/** The provider of an execution source, or null for `api`. */
export function providerOfSource(source: string): string | null {
  return source.endsWith("_subscription") ? source.slice(0, -"_subscription".length) : null
}

/** The providers offered to this user; empty unless local AI is available. */
export function localAiProviders(user: Pick<UserResponse, "local_ai_available" | "local_ai_providers"> | null | undefined): LocalAiProvider[] {
  return user?.local_ai_available === true ? user.local_ai_providers ?? [] : []
}

/** A provider's name: the server's, else its key capitalized ("codex" → "Codex") for a choice the list no longer has. */
export function providerName(provider: string, providers: readonly LocalAiProvider[] = []): string {
  return providers.find((p) => p.key === provider)?.name ?? `${provider.charAt(0).toUpperCase()}${provider.slice(1)}`
}
