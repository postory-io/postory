import { isSubscriptionModel } from "@/hooks/useModelMenu";
import type { CreditCosts } from "@/services/plans";

/** What a chat message costs on one model, and what each post it writes adds. */
export interface ChatPrice {
  message: number;
  post: number;
}

/**
 * The price of a message on the model `slug`, from the live catalog. Null without prices (the open edition, a catalog
 * that can't be read). A local subscription's message is free; a model the catalog does not list (a cached older
 * catalog) and none named cost the default's.
 */
export function chatPriceOf(costs: CreditCosts | null | undefined, slug?: string | null): ChatPrice | null {
  if (!costs) return null;
  if (isSubscriptionModel(slug)) return { message: 0, post: 0 };
  const own = costs.chat_models?.find((model) => model.slug === slug);
  return own ? { message: own.message, post: own.post } : { message: costs.chat, post: costs.first_post ?? 0 };
}
