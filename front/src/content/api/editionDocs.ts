import type { MessageDescriptor } from "react-intl";

import { SITE_URL } from "@/edition/site";

/**
 * What the API docs say only where plans and credits are sold: nothing here. Refusals the API can answer only there
 * are left out of the errors page, and no reference tag's summary names a price.
 */
export const SALE_ONLY_ERRORS: ReadonlySet<string> = new Set([
  "credit_limit", "budget_exceeded", "quote_changed", "plan_limit", "trial_limit", "plan_required", "subscription_required", "plan_not_active",
  "storage_not_active", "channels_not_active", "connection_suspended", "publishing_limit", "scheduled_posts_limit",
]);

/** What each of those refusals means, on the errors page of a server that answers them: none here. */
export const SALE_ONLY_ERROR_HELP: Readonly<Record<string, MessageDescriptor>> = {};

/** Reference tags whose summary names what they cost, over the plain ones (`docsMetadata.TAG_SUMMARIES`). */
export const PRICED_TAG_SUMMARIES: Record<string, string> = {};

/** Where a refusal's problem+json `type` points: this install's own errors page. */
export const PROBLEM_TYPE_BASE = `${SITE_URL}/docs/api/errors#`;
