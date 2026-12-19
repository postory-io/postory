"use client";

/**
 * The dialogs the root providers open — the limit wall, buy credits, the plans, X
 * reconnect and every account's Reconnect, the account conflict, publish results and failures, the local
 * subscription sign-in — in one module that
 * lazyRootDialogs loads on the first open, never with the page.
 * Most visitors never open one; their code had been in every page's bundle and
 * their utilities in the stylesheet every public page's first paint waits on.
 *
 * It imports the full utility sheet, which loads with it, and so
 * scripts/tailwind-public-sources.mjs leaves it out of globals.css: import it
 * only through `import()`, or the sheet blocks the importing page's paint.
 */
import "@/app/app-utilities.css";

export { LimitReachedDialog } from "@/components/billing/LimitReachedDialog";
export { BuyCreditsDialog } from "@/components/billing/BuyCreditsDialog";
export { PlansDialog } from "@/components/billing/plans/PlansDialog";
export { StartNowDialog } from "@/components/billing/plans/StartNowDialog";
export { PlanChangeDialog } from "@/components/billing/plans/PlanChangeDialog";
export { XReauthDialogs } from "@/components/connectors/XReauthDialogs";
export { ReconnectDialog } from "@/components/connectors/ReconnectDialog";
export { SocialAccountConflictModal } from "@/components/connectors/SocialAccountConflictModal";
export { PublishBatchResultsDialog } from "@/components/post/PublishBatchResultsDialog";
export { PublishFailuresDialog } from "@/components/post/PublishFailuresDialog";
export { SubscriptionLoginDialog } from "@/components/localAi/SubscriptionLoginDialog";
